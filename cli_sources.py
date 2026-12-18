"""Query installed CLIs; never persist or expose their raw output."""
import datetime as dt, json, os, pathlib, platform, queue, re, shutil, subprocess, sys, threading, time, tomllib, urllib.error, urllib.request
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from agent_usage import FormatError, number, local

def unknown(provider,reason): return dict(provider=provider,status='unknown',reason=reason,windows=[])
def window(name,minutes,used,reset,now):
    number(used)
    if not 0<=used<=100 or (reset is not None and number(reset)<=now): raise FormatError('invalid or expired CLI window')
    result=dict(window=name,window_minutes=minutes,status='known',used_percent=used,observed_at=local(now),age_seconds=0,reset_local=local(reset) if reset is not None else None,remaining_seconds=round(reset-now) if reset is not None else None,pace='exhausted' if used==100 else 'unknown')
    if used<100:
        result['pace_reason']='reset time unavailable' if reset is None else 'need two observations spanning at least 60 seconds within the last hour'
    return result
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
        m=re.fullmatch(r'Current (week \(([^)]+)\)|session): (\d+(?:\.\d+)?)% used(?: [·•] (?!resets )[^·•]+)?(?: [·•] resets (.+))?',line.strip())
        if not m: raise FormatError('Claude usage format changed')
        label,model,used,reset=m.groups()
        if model and model not in ('all models','Fable','Opus','Sonnet','Haiku'): raise FormatError('unrecognized Claude window')
        windows.append(window('weekly '+model if model else 'session',10080 if model else 300,float(used),reset_time(reset,now) if reset else None,now))
    if not windows: raise FormatError('Claude /usage returned no recognized windows')
    return dict(provider='claude',status='known',source='claude /usage',windows=windows)
def claude_usage(timeout=90):
    exe=shutil.which('claude')
    if not exe: return unknown('claude','Claude CLI not found')
    try:
        p=subprocess.run([exe,'-p','--no-session-persistence','/usage'],stdin=subprocess.DEVNULL,capture_output=True,timeout=timeout)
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


def parse_antigravity(result, now):
    command = result.get('command') if isinstance(result, dict) else None
    if not isinstance(command, dict) or command.get('name') != 'usage' or result.get('status') != 'SUCCESS':
        raise FormatError('Antigravity returned no successful quota report')
    data = command.get('data')
    groups = data.get('groups') if isinstance(data, dict) else None
    if not isinstance(groups, list):
        raise FormatError('Antigravity quota format changed')

    durations = {'5h': 300, 'weekly': 10080}
    windows = []
    for group in groups:
        name = group.get('name') if isinstance(group, dict) else None
        if not isinstance(name, str) or not name.strip() or not name.isprintable():
            raise FormatError('Antigravity quota group format changed')
        buckets = group.get('buckets')
        if not isinstance(buckets, list):
            raise FormatError('Antigravity quota bucket format changed')
        for bucket in buckets:
            period = bucket.get('window') if isinstance(bucket, dict) else None
            if not isinstance(period, str) or period not in durations:
                continue
            label = f'{name.strip()} ({period})'
            try:
                remaining = number(bucket.get('remaining_fraction'))
                if not 0 <= remaining <= 1:
                    raise FormatError('invalid remaining quota')
                reset_text = bucket.get('reset_time')
                reset = None
                if reset_text is not None and reset_text != '':
                    date = dt.datetime.fromisoformat(reset_text)
                    if date.tzinfo is None:
                        raise FormatError('reset timestamp has no time zone')
                    reset = date.timestamp()
                used = round((1 - remaining) * 100, 6)
                windows.append(window(label, durations[period], used, reset, now))
            except (ValueError, TypeError, OverflowError, OSError):
                windows.append(dict(window=label, window_minutes=durations[period], status='unknown',
                                    reason='Antigravity returned an invalid, missing, or expired quota value'))
    if not windows:
        raise FormatError('Antigravity returned no supported quota windows')
    status = 'known' if any(w['status'] == 'known' for w in windows) else 'unknown'
    return dict(provider='antigravity', status=status, source='agy /usage', windows=windows)


def antigravity_executable(home):
    exe = shutil.which('agy')
    if exe or os.name != 'nt':
        return exe
    local_app_data = os.environ.get('LOCALAPPDATA')
    if local_app_data:
        candidate = pathlib.Path(local_app_data) / 'agy/bin/agy.exe'
        if candidate.is_file():
            return str(candidate)

    architecture = {'amd64': 'x64', 'arm64': 'arm64'}.get(platform.machine().lower())
    if not architecture:
        return None
    roots = []
    t3_home = os.environ.get('T3CODE_HOME')
    if t3_home:
        roots.append(pathlib.Path(t3_home))
    roots.append(home / '.t3')
    for root in roots:
        managed = root / 'tools/antigravity-acp' / f'win32-{architecture}'
        try:
            release = json.loads((managed / 'active.json').read_text(encoding='utf-8'))
            release_id = release.get('releaseId') if isinstance(release, dict) else None
            if isinstance(release_id, str) and re.fullmatch(r'[a-f0-9]{64}', release_id):
                candidate = managed / 'versions' / release_id / 'agy.exe'
                if candidate.is_file():
                    return str(candidate)
        except (OSError, ValueError):
            pass
    return None


def antigravity_env(base=None):
    source = os.environ if base is None else base
    env = {k: v for k, v in source.items() if not k.startswith(('ANTIGRAVITY_', 'AGY_ACP_'))}
    gemini_home = env.get('GEMINI_HOME')
    if gemini_home:
        app_data = source.get('ANTIGRAVITY_APP_DATA_DIR')
        try:
            gh_path = pathlib.Path(gemini_home).resolve()
            is_acp_parent = bool(app_data) and pathlib.Path(app_data).resolve().parent == gh_path
        except OSError:
            gh_path = pathlib.Path(gemini_home)
            is_acp_parent = False
        if is_acp_parent or ((gh_path / 'antigravity-acp').is_dir() and not (gh_path / 'antigravity-cli').is_dir()):
            env.pop('GEMINI_HOME', None)
    return env


def run_antigravity_usage(exe, env, timeout):
    p = subprocess.Popen(
        [exe, '--settings', '{"disableSlashCommands":false}', '--log-file', os.devnull,
         '-p', '/usage', '--output-format', 'json'],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
    )
    auth_required = threading.Event()
    chunks = []
    def read_stdout():
        try:
            chunks.append(p.stdout.read())
        except OSError:
            pass
    def watch_stderr():
        try:
            for line in p.stderr:
                if b'Authentication required' in line or b'Please sign in' in line:
                    auth_required.set()
                    try:
                        p.terminate()
                    except OSError:
                        pass
                    break
        except OSError:
            pass
    out_thread = threading.Thread(target=read_stdout, daemon=True)
    err_thread = threading.Thread(target=watch_stderr, daemon=True)
    out_thread.start()
    err_thread.start()
    try:
        p.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        p.terminate()
        try:
            p.wait(timeout=2)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
        if not auth_required.is_set():
            raise
    finally:
        if p.poll() is None:
            p.terminate()
            try:
                p.wait(timeout=2)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
        out_thread.join(timeout=2)
        err_thread.join(timeout=1)
        for stream in (p.stdout, p.stderr):
            if stream:
                try:
                    stream.close()
                except OSError:
                    pass
    if auth_required.is_set():
        return None, True
    return subprocess.CompletedProcess(p.args, p.returncode, stdout=b''.join(chunks)), False


def antigravity_usage(home=None, timeout=20):
    exe = antigravity_executable(home if home is not None else pathlib.Path.home())
    if not exe:
        return unknown('antigravity', 'Antigravity CLI (agy) not found')

    env = antigravity_env()
    try:
        version = subprocess.run([exe, '--version'], stdin=subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5, env=env)
        parts = re.fullmatch(rb'(\d{1,6})\.(\d{1,6})\.(\d{1,6})', version.stdout.strip())
        # Require the current CLI and its session settings override.
        if version.returncode or not parts or tuple(map(int, parts.groups())) < (1, 5, 14):
            return unknown('antigravity', 'Antigravity CLI 1.5.14 or newer is required')
        result, needs_auth = run_antigravity_usage(exe, env, timeout)
        if needs_auth:
            return unknown('antigravity', 'Antigravity CLI not signed in; run agy to sign in with your Google AI subscription')
        if result.returncode:
            return unknown('antigravity', 'agy /usage failed; check Antigravity CLI version and subscription sign-in')
        return parse_antigravity(json.loads(result.stdout), time.time())
    except subprocess.TimeoutExpired:
        return unknown('antigravity', 'Antigravity CLI timed out; check subscription sign-in')
    except FormatError as e:
        return unknown('antigravity', str(e))
    except (OSError, ValueError, RecursionError):
        return unknown('antigravity', 'agy /usage failed or returned invalid JSON')


def parse_opencode_go(result, now):
    if not isinstance(result, dict) or 'data' not in result:
        raise FormatError('OpenCode usage response changed')
    data = result['data']
    if data is None:
        return unknown('opencode-go', 'OpenCode CLI not signed in to OpenCode Console; run opencode auth login')
    if not isinstance(data, dict):
        raise FormatError('OpenCode usage response changed')
    go = data.get('go')
    if go is None:
        return unknown('opencode-go', 'No active OpenCode Go subscription found for the signed-in OpenCode workspace')
    if not isinstance(go, dict):
        raise FormatError('OpenCode Go usage format changed')

    specs = (
        ('rolling', '5h', 300),
        ('weekly', 'weekly', 10080),
        ('monthly', 'monthly', None),
    )
    windows = []
    for key, label, minutes in specs:
        meter = go.get(key)
        if not isinstance(meter, dict):
            raise FormatError('OpenCode Go meter missing or format changed')
        try:
            used = number(meter['percent'])
            limited = meter['limited']
            resets_ms = number(meter['resetsAt'])
        except KeyError:
            raise FormatError('OpenCode Go required field missing') from None
        if type(limited) is not bool:
            raise FormatError('OpenCode Go limited flag changed')
        w = window(label, minutes, used, resets_ms / 1000, now)
        if limited:
            w['pace'] = 'exhausted'
            w.pop('pace_reason', None)
        windows.append(w)
    return dict(provider='opencode-go', status='known', source='opencode api /api/experimental/usage/limits', windows=windows)


def opencode_executable(home):
    if os.name == 'nt':
        exe = shutil.which('opencode.exe') or shutil.which('opencode.cmd') or shutil.which('opencode')
        if exe:
            path = pathlib.Path(exe)
            if path.suffix.lower() == '.cmd':
                direct = path.parent / 'node_modules/@opencode/cli/bin/opencode.exe'
                if direct.is_file():
                    return str(direct)
            return exe
        candidate = home / '.opencode/bin/opencode.exe'
        return str(candidate) if candidate.is_file() else None
    exe = shutil.which('opencode')
    if exe:
        return exe
    candidate = home / '.opencode/bin/opencode'
    return str(candidate) if candidate.is_file() else None


def opencode_go_usage(home=None, timeout=25):
    exe = opencode_executable(home if home is not None else pathlib.Path.home())
    if not exe:
        return unknown('opencode-go', 'OpenCode CLI not found')
    try:
        p = subprocess.run(
            [exe, 'api', '--standalone', 'GET', '/api/experimental/usage/limits'],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
        )
        if p.returncode:
            return unknown('opencode-go', 'opencode usage limits request failed; check OpenCode CLI version and sign-in')
        return parse_opencode_go(json.loads(p.stdout), time.time())
    except subprocess.TimeoutExpired:
        return unknown('opencode-go', 'OpenCode CLI timed out')
    except FormatError as e:
        return unknown('opencode-go', str(e))
    except (OSError, ValueError, RecursionError):
        return unknown('opencode-go', 'opencode usage limits request failed or returned invalid JSON')


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


DEVIN_API_ORIGIN = 'https://server.codeium.com'


def _devin_reset_unix(value):
    if value is None:
        return None
    if isinstance(value, str):
        if not re.fullmatch(r'\d{1,12}', value):
            raise FormatError('invalid Devin reset timestamp')
        ts = int(value)
    else:
        ts = number(value)
        if ts < 0:
            raise FormatError('invalid Devin reset timestamp')
    return None if ts == 0 else ts


def parse_devin(result, now):
    if not isinstance(result, dict):
        raise FormatError('Devin usage response changed')
    user_status = result.get('userStatus')
    if not isinstance(user_status, dict):
        raise FormatError('Devin userStatus missing or format changed')
    plan_status = user_status.get('planStatus')
    if plan_status is None:
        return unknown('devin', 'Devin account has no active plan status')
    if not isinstance(plan_status, dict):
        raise FormatError('Devin planStatus format changed')
    plan_info = plan_status.get('planInfo')
    if plan_info is None:
        plan_info = {}
    elif not isinstance(plan_info, dict):
        raise FormatError('Devin planInfo format changed')

    hide_daily = plan_info.get('hideDailyQuota', False)
    hide_weekly = plan_info.get('hideWeeklyQuota', False)
    if type(hide_daily) is not bool or type(hide_weekly) is not bool:
        raise FormatError('Devin quota visibility flag changed')
    billing_strategy = plan_info.get('billingStrategy')
    if billing_strategy is not None and not isinstance(billing_strategy, str):
        raise FormatError('Devin billingStrategy format changed')

    specs = (
        ('daily', 1440, 'dailyQuotaRemainingPercent', 'dailyQuotaResetAtUnix', hide_daily),
        ('weekly', 10080, 'weeklyQuotaRemainingPercent', 'weeklyQuotaResetAtUnix', hide_weekly),
    )
    windows = []
    for label, minutes, pct_key, reset_key, hidden in specs:
        if hidden:
            continue
        has_pct = pct_key in plan_status and plan_status[pct_key] is not None
        has_reset = reset_key in plan_status and plan_status[reset_key] is not None
        if not has_pct and not has_reset:
            continue
        reset = _devin_reset_unix(plan_status.get(reset_key))
        if has_pct:
            remaining = number(plan_status[pct_key])
        elif billing_strategy == 'BILLING_STRATEGY_QUOTA' and reset is not None:
            # Proto3 JSON omits zero scalar values (0% remaining == 100% used).
            remaining = 0
        else:
            raise FormatError('Devin quota percentage missing')
        if not 0 <= remaining <= 100:
            raise FormatError('invalid Devin remaining quota')
        used = round(100 - remaining, 6)
        windows.append(window(label, minutes, used, reset, now))

    if not windows:
        if billing_strategy and billing_strategy != 'BILLING_STRATEGY_QUOTA':
            return unknown('devin', 'Devin plan does not report percentage quota windows')
        raise FormatError('Devin returned no supported quota windows')
    return dict(provider='devin', status='known', source='devin SeatManagementService/GetUserStatus', windows=windows)


def devin_credentials_path(home):
    candidates = []
    if os.name == 'nt':
        appdata = os.environ.get('APPDATA')
        if appdata:
            candidates.append(pathlib.Path(appdata) / 'devin/credentials.toml')
        candidates.append(home / 'AppData/Roaming/devin/credentials.toml')
        candidates.append(home / '.config/devin/credentials.toml')
    elif sys.platform == 'darwin':
        candidates.append(home / 'Library/Application Support/devin/credentials.toml')
        candidates.append(home / '.config/devin/credentials.toml')
    else:
        xdg = os.environ.get('XDG_CONFIG_HOME')
        if xdg:
            candidates.append(pathlib.Path(xdg) / 'devin/credentials.toml')
        candidates.append(home / '.config/devin/credentials.toml')
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def devin_usage(home=None, timeout=15):
    cred_path = devin_credentials_path(home if home is not None else pathlib.Path.home())
    if not cred_path:
        return unknown('devin', 'Devin credentials not found; run devin auth login')
    try:
        cfg = tomllib.loads(cred_path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return unknown('devin', 'Devin credentials could not be read or parsed')
    api_key = cfg.get('windsurf_api_key')
    if not isinstance(api_key, str) or not api_key.strip():
        return unknown('devin', 'Devin credentials missing API key; run devin auth login')
    server_url = cfg.get('api_server_url')
    if server_url is not None:
        if not isinstance(server_url, str) or server_url.rstrip('/') != DEVIN_API_ORIGIN:
            return unknown('devin', 'Devin custom API server URL is not supported')

    body = json.dumps({
        'metadata': {
            'api_key': api_key.strip(),
            'ide_name': 'chisel',
            'ide_version': '1.0.0',
            'extension_name': 'chisel',
            'extension_version': '1.0.0',
        }
    }).encode('utf-8')
    # Fixed HTTPS origin and no redirects: credential never leaves server.codeium.com.
    req = urllib.request.Request(
        DEVIN_API_ORIGIN + '/exa.seat_management_pb.SeatManagementService/GetUserStatus',
        data=body,
        headers={'Content-Type': 'application/json'},
    )
    opener = urllib.request.build_opener(_NoRedirect())
    try:
        with opener.open(req, timeout=timeout) as response:
            raw = response.read(2_000_001)
        if len(raw) > 2_000_000:
            return unknown('devin', 'Devin usage response too large')
        return parse_devin(json.loads(raw), time.time())
    except urllib.error.HTTPError as e:
        with e:
            if e.code in (401, 403):
                return unknown('devin', 'Devin login expired or unauthorized; run devin auth login')
            return unknown('devin', f'Devin usage request rejected (HTTP {e.code})')
    except TimeoutError:
        return unknown('devin', 'Devin usage request timed out')
    except FormatError as e:
        return unknown('devin', str(e))
    except (OSError, ValueError, RecursionError):
        return unknown('devin', 'Devin usage request failed or returned invalid JSON')


def parse_grok(result, now):
    if not isinstance(result, dict) or result.get('status') != 'ok':
        raise FormatError('Grok Build usage response not ok')
    period = str(result.get('period') or 'weekly').strip().lower()
    minutes = {
        'session': 300,
        '5h': 300,
        'daily': 1440,
        'weekly': 10080,
        'monthly': None,
    }.get(period)
    try:
        used = number(result['usedPercent'])
    except KeyError:
        raise FormatError('Grok Build response missing usedPercent') from None
    reset_ts = None
    raw_reset = result.get('resetsAt')
    if isinstance(raw_reset, str) and raw_reset.strip():
        try:
            reset_ts = dt.datetime.fromisoformat(raw_reset.strip().replace('Z', '+00:00')).timestamp()
        except ValueError:
            raise FormatError('Grok Build invalid resetsAt timestamp') from None
        if reset_ts <= now:
            reset_ts = None
    return dict(
        provider='grok-build',
        status='known',
        source='grok usage --json',
        windows=[window(period or 'weekly', minutes, used, reset_ts, now)],
    )


def grok_usage(home=None, timeout=20):
    exe = shutil.which('grok')
    if not exe and home is not None:
        candidate = home / '.grok' / 'bin' / ('grok.exe' if platform.system() == 'Windows' else 'grok')
        if candidate.is_file():
            exe = str(candidate)
    if not exe:
        return unknown('grok-build', 'Grok Build CLI not found')
    try:
        p = subprocess.run(
            [exe, 'usage', '--json'],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=timeout,
        )
        if p.returncode:
            return unknown('grok-build', 'grok usage --json failed')
        raw = p.stdout.decode('utf-8', errors='replace').strip()
        if not raw:
            return unknown('grok-build', 'grok usage --json returned empty output')
        return parse_grok(json.loads(raw), time.time())
    except subprocess.TimeoutExpired:
        return unknown('grok-build', 'grok usage --json timed out')
    except FormatError as e:
        return unknown('grok-build', str(e))
    except (OSError, ValueError):
        return unknown('grok-build', 'grok usage --json failed or returned invalid JSON')


def live_usage(home):
    marker=pathlib.Path(__file__).parent/'cache/pace-reset-at'
    def generation():
        try: return float(marker.read_text(encoding='ascii'))
        except FileNotFoundError: return 0
        except (OSError,ValueError): return time.time()
    started_generation=generation()
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=6) as pool:
        queries = [
            pool.submit(claude_usage),
            pool.submit(codex_usage),
            pool.submit(antigravity_usage, home),
            pool.submit(opencode_go_usage, home),
            pool.submit(devin_usage, home),
            pool.submit(grok_usage, home),
        ]
        result = [query.result() for query in queries]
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
            if w['status'] != 'known' or w['reset_local'] is None:
                continue
            key=[provider['provider'],w['window'],w['reset_local']]
            prior=[x for x in history if isinstance(x,dict) and x.get('key')==key and isinstance(x.get('t'),(int,float)) and 60<=now-x['t']<=3600 and isinstance(x.get('used'),(int,float)) and 0<=x['used']<=w['used_percent']]
            if prior and w['used_percent']<100 and w['pace']!='exhausted':
                a=min(prior,key=lambda x:x['t']); rate=(w['used_percent']-a['used'])/(now-a['t']); end=now+(100-w['used_percent'])/rate if rate else None
                w['pace']='runs_out_before_reset' if end and end<dt.datetime.fromisoformat(w['reset_local']).timestamp() else 'lasts_until_reset'
                w['estimated_exhaustion_local']=local(end) if end else None; w.pop('pace_reason',None)
            additions.append(dict(key=key,t=now,used=w['used_percent']))
    try:
        path.parent.mkdir(exist_ok=True)
        history=[x for x in history if isinstance(x,dict) and isinstance(x.get('t'),(int,float)) and now-x['t']<=3600]
        # Atomic replacement prevents partial JSON for simultaneous readers.
        import tempfile
        with tempfile.NamedTemporaryFile(mode='w',dir=path.parent,delete=False) as f:
            json.dump((history+additions)[-10000:],f); temp=f.name
        if generation()==started_generation: os.replace(temp,path)
        else: os.unlink(temp)
    except OSError: pass
    return result
