"""Query installed CLIs; never persist or expose their raw output."""
import datetime as dt, json, pathlib, queue, re, shutil, subprocess, threading, time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from agent_usage import FormatError, number, local

def unknown(provider,reason): return dict(provider=provider,status='unknown',reason=reason,windows=[])
def window(name,minutes,used,reset,now):
    number(used); number(reset)
    if not 0<=used<=100 or reset<=now: raise FormatError('invalid or expired CLI window')
    return dict(window=name,window_minutes=minutes,status='known',used_percent=used,observed_at=local(now),age_seconds=0,reset_local=local(reset),remaining_seconds=round(reset-now),pace='exhausted' if used==100 else 'unknown',pace_reason='need two observations spanning at least 60 seconds within the last hour')
def reset_time(text,now):
    m=re.fullmatch(r'([A-Z][a-z]{2}) (\d{1,2}), (\d{1,2})(?::(\d{2}))?(am|pm) \(([^)]+)\)',text)
    if not m: raise FormatError('Claude reset format changed')
    mon,day,hour,minute,ampm,zone=m.groups()
    try: tz=ZoneInfo(zone)
    except ZoneInfoNotFoundError:
        # Windows Python has no bundled IANA database. Accept only a verified
        # matching local Windows zone; astimezone applies date-specific DST.
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,r'SYSTEM\CurrentControlSet\Control\TimeZoneInformation') as key:
            keyname=winreg.QueryValueEx(key,'TimeZoneKeyName')[0]
        if (zone,keyname) != ('Europe/Prague','Central Europe Standard Time'): raise FormatError('reset timezone unavailable')
        tz=None
    current=dt.datetime.fromtimestamp(now,tz).year
    for year in (current,current+1):
        try:
            d=dt.datetime(year,dt.datetime.strptime(mon,'%b').month,int(day),int(hour)%12+(12 if ampm=='pm' else 0),int(minute or 0))
            t=d.replace(tzinfo=tz).timestamp() if tz else d.astimezone().timestamp()
        except ValueError: raise FormatError('invalid Claude reset date') from None
        if t>=now-60: return t
    raise FormatError('invalid Claude reset date')
def parse_claude(text,now):
    windows=[]
    for line in text.splitlines():
        if not re.match(r'Current (week|session)',line): continue
        m=re.fullmatch(r'Current (week \(([^)]+)\)|session): (\d+(?:\.\d+)?)% used [·•] resets (.+)',line.strip())
        if not m: raise FormatError('Claude usage format changed')
        label,model,used,reset=m.groups()
        if model and model not in ('all models','Fable','Opus','Sonnet','Haiku'): raise FormatError('unrecognized Claude window')
        windows.append(window('weekly '+model if model else 'session',10080 if model else 300,float(used),reset_time(reset,now),now))
    if not windows: raise FormatError('Claude /usage returned no recognized windows')
    return dict(provider='claude',status='known',source='claude /usage',windows=windows)
def claude_usage(timeout=90):
    exe=shutil.which('claude')
    if not exe: return unknown('claude','Claude CLI not found')
    try:
        p=subprocess.run([exe,'-p','--no-session-persistence','/usage'],capture_output=True,timeout=timeout)
        if p.returncode: return unknown('claude','Claude /usage failed')
        try: output=p.stdout.decode('utf-8')
        except UnicodeDecodeError: output=p.stdout.decode('cp1252')
        return parse_claude(output,time.time())
    except subprocess.TimeoutExpired: return unknown('claude','Claude /usage timed out')
    except (OSError,FormatError): return unknown('claude','Claude /usage format changed or reset timezone unavailable')
def parse_codex(result,now):
    if not isinstance(result,dict) or not isinstance(result.get('rateLimits'),dict): raise FormatError('Codex response changed')
    r=result['rateLimits']; windows=[]
    for slot in ('primary','secondary'):
        w=r.get(slot)
        if w is None: continue
        if not isinstance(w,dict): raise FormatError('Codex window changed')
        try:
            minutes=number(w['windowDurationMins'])
            if minutes<=0: raise FormatError('invalid Codex duration')
            windows.append(window(str(minutes)+' min',minutes,number(w['usedPercent']),number(w['resetsAt']),now))
        except KeyError: raise FormatError('Codex required field missing') from None
    if not windows: raise FormatError('Codex returned no limit windows')
    return dict(provider='codex',status='known',source='codex app-server account/rateLimits/read',windows=windows)
def codex_rpc(method,params,timeout=30):
    exe=shutil.which('codex.cmd') or shutil.which('codex')
    if not exe: raise FormatError('Codex CLI not found')
    p=None
    try:
        p=subprocess.Popen([exe,'app-server','--stdio'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,encoding='utf-8')
        q=queue.Queue()
        def reader():
            for line in p.stdout:
                try: q.put(json.loads(line))
                except ValueError: q.put(None)
            q.put(None)
        threading.Thread(target=reader,daemon=True).start()
        def send(d): p.stdin.write(json.dumps(d)+'\n'); p.stdin.flush()
        send(dict(id=1,method='initialize',params=dict(clientInfo=dict(name='agent_usage',version='0.2'))))
        deadline=time.monotonic()+timeout
        while True:
            if time.monotonic()>=deadline: raise queue.Empty()
            d=q.get(timeout=max(.01,deadline-time.monotonic()))
            if not isinstance(d,dict): raise FormatError('Codex protocol changed')
            if d.get('id')==1:
                if 'error' in d: raise FormatError('Codex initialization failed')
                send(dict(method='initialized'))
                send(dict(id=2,method=method,params=params))
            if d.get('id')==2:
                if 'error' in d: raise FormatError('Codex usage request failed')
                return d.get('result')
    except (OSError,ValueError,queue.Empty): raise FormatError('Codex CLI request failed, timed out, or format changed') from None
    finally:
        if p:
            try: p.stdin.close()
            except OSError: pass
            try: p.wait(timeout=3)
            except subprocess.TimeoutExpired:
                p.terminate()
                try: p.wait(timeout=2)
                except subprocess.TimeoutExpired: p.kill(); p.wait()

def codex_usage(timeout=30):
    try:
        return parse_codex(codex_rpc('account/rateLimits/read',dict(excludeResetCreditDetails=True),timeout),time.time())
    except FormatError as e:
        return unknown('codex',str(e))


def live_usage(home):
    marker=pathlib.Path(__file__).parent/'cache/pace-reset-at'
    def generation():
        try: return float(marker.read_text(encoding='ascii'))
        except FileNotFoundError: return 0
        except (OSError,ValueError): return time.time()
    started_generation=generation()
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=2) as pool:
        a=pool.submit(claude_usage); b=pool.submit(codex_usage)
        result=[a.result(),b.result()]
    # Persist only sanitized percentages and times, inside the project.
    path=pathlib.Path(__file__).parent/'cache/observations.json'
    try:
        history=json.loads(path.read_text()) if path.exists() else []
        if not isinstance(history,list):history=[]
    except (OSError,ValueError):history=[]
    current_generation=generation()
    if current_generation!=started_generation: return result
    history=[x for x in history if isinstance(x,dict) and isinstance(x.get('t'),(int,float)) and x['t']>=current_generation]
    now=time.time(); additions=[]
    for provider in result:
        for w in provider['windows']:
            key=[provider['provider'],w['window'],w['reset_local']]
            prior=[x for x in history if isinstance(x,dict) and x.get('key')==key and isinstance(x.get('t'),(int,float)) and 60<=now-x['t']<=3600 and isinstance(x.get('used'),(int,float)) and 0<=x['used']<=w['used_percent']]
            if prior and w['used_percent']<100:
                a=min(prior,key=lambda x:x['t']); rate=(w['used_percent']-a['used'])/(now-a['t']); end=now+(100-w['used_percent'])/rate if rate else None
                w['pace']='runs_out_before_reset' if end and end<dt.datetime.fromisoformat(w['reset_local']).timestamp() else 'lasts_until_reset'
                w['estimated_exhaustion_local']=local(end) if end else None; w.pop('pace_reason',None)
            additions.append(dict(key=key,t=now,used=w['used_percent']))
    try:
        path.parent.mkdir(exist_ok=True)
        history=[x for x in history if isinstance(x,dict) and isinstance(x.get('t'),(int,float)) and now-x['t']<=3600]
        # Atomic replacement prevents partial JSON for simultaneous readers.
        import tempfile,os
        with tempfile.NamedTemporaryFile(mode='w',dir=path.parent,delete=False) as f:
            json.dump((history+additions)[-10000:],f); temp=f.name
        if generation()==started_generation: os.replace(temp,path)
        else: os.unlink(temp)
    except OSError: pass
    return result
