"""Read-only local subscription snapshots. No network or credential access."""
import argparse, datetime as dt, json, math, os, pathlib, sys
if __name__=='__main__': sys.modules['agent_usage']=sys.modules[__name__]
UTC=dt.timezone.utc
class FormatError(ValueError): pass
def number(v):
    if isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v): raise FormatError('invalid numeric field')
    return v
def stamp(v):
    try: return dt.datetime.fromisoformat(v.replace('Z','+00:00')).timestamp()
    except (ValueError,TypeError,AttributeError): raise FormatError('invalid timestamp') from None
def local(t): return dt.datetime.fromtimestamp(t,UTC).astimezone().isoformat(timespec='seconds')
def read_records(root,pattern):
    for p in sorted(root.rglob(pattern), key=lambda p:p.stat().st_mtime, reverse=True)[:40]:
        try:
            with p.open(encoding='utf-8') as f:
                for line in f:
                    try: d=json.loads(line)
                    except json.JSONDecodeError:
                        if not line.endswith('\n'): continue # active append
                        raise FormatError('malformed JSONL record') from None
                    if not isinstance(d,dict): raise FormatError('JSONL record is not an object')
                    yield d
        except OSError: raise FormatError('cannot read local session records') from None
def collect(home,now=None):
    now=now or dt.datetime.now(UTC).timestamp(); points={}; errors=[]
    try:
        for d in read_records(home/'.codex/sessions','rollout-*.jsonl'):
            if d.get('type')!='event_msg': continue
            p=d.get('payload')
            if not isinstance(p,dict): raise FormatError('event payload changed')
            if p.get('type')!='token_count': continue
            r=p.get('rate_limits')
            if r is None: continue
            if not isinstance(r,dict): raise FormatError('rate_limits changed')
            # Other model-specific buckets are not interchangeable with subscription limits.
            if r.get('limit_id') not in (None,'codex'): continue
            for slot in ('primary','secondary'):
                w=r.get(slot)
                if w is None: continue
                if not isinstance(w,dict): raise FormatError('window schema changed')
                try: used=number(w['used_percent']); minutes=number(w['window_minutes']); reset=number(w['resets_at']); t=stamp(d['timestamp'])
                except KeyError: raise FormatError('required rate-limit field missing') from None
                if not 0<=used<=100 or minutes<=0 or reset<=0: raise FormatError('rate-limit value out of range')
                points.setdefault(minutes,[]).append((t,used,reset))
    except FormatError as e: errors.append(str(e))
    windows=[]
    if not errors:
        for minutes,ps in sorted(points.items()):
            ps=sorted(set(ps)); t,used,reset=ps[-1]; age=max(0,now-t)
            w=dict(window_minutes=minutes,observed_at=local(t),age_seconds=round(age),reset_local=local(reset),remaining_seconds=max(0,round(reset-now)))
            if now>=reset or age>900:
                w.update(status='unknown',reason='snapshot expired' if now>=reset else 'snapshot older than 15 minutes'); windows.append(w); continue
            w.update(status='known',used_percent=used,pace='unknown',pace_reason='need two increasing snapshots spanning at least 60 seconds within the last hour')
            prior=[x for x in ps if x[2]==reset and 60<=t-x[0]<=3600 and x[1]<=used]
            if prior:
                a=prior[0]; rate=(used-a[1])/(t-a[0]); end=t+(100-used)/rate if rate>0 else None
                w.update(pace='exhausted' if used>=100 else 'runs_out_before_reset' if end is not None and end<reset else 'lasts_until_reset',estimated_exhaustion_local=local(end) if end is not None else None)
                w.pop('pace_reason',None)
            windows.append(w)
    codex=dict(provider='codex',status='known' if any(w['status']=='known' for w in windows) and not errors else 'unknown',windows=windows)
    if errors or not windows: codex['reason']='; '.join(errors) if errors else 'no supported local rate-limit snapshots'
    return [dict(provider='claude',status='unknown',reason='local quota rejection records contain no percentage; no supported local percentage source verified',windows=[]),codex]
def format_percent(used):
    if used==0: return '0'
    if used==100: return '100'
    if used<0.1: return '<0.1'
    if used>99.9: return '99.9'
    return f'{round(used,1):g}'
def render(data):
    lines=[]
    for p in data:
        lines.append(p['provider']+': '+p['status']+(' - '+p['reason'] if 'reason' in p else ''))
        for w in p['windows']:
            prefix='  '+w.get('window',str(w['window_minutes'])+' min')+': '
            if w['status']=='unknown': lines.append(prefix+'unknown - '+w['reason']); continue
            reset = 'unknown'
            if w['reset_local'] is not None:
                reset = w['reset_local']+' (in '+str(dt.timedelta(seconds=w['remaining_seconds']))+')'
            lines.append(prefix+format_percent(w['used_percent'])+'% used; reset '+reset+'; pace '+w['pace']+('; exhaustion '+w['estimated_exhaustion_local'] if w.get('estimated_exhaustion_local') else '')+('; '+w['pace_reason'] if w.get('pace_reason') else '')+'; observed '+w['observed_at'])
    return '\n'.join(lines)
def main():
    p=argparse.ArgumentParser(description='Subscription usage and explicit banked reset redemption')
    p.add_argument('--json',action='store_true')
    p.add_argument('command',nargs='?',choices=['install','uninstall','resets','reset'])
    p.add_argument('provider',nargs='?',choices=['claude','codex'])
    p.add_argument('--kind',choices=['weekly','fable','full'])
    p.add_argument('--execute',action='store_true',help='spend a reset; otherwise preview only')
    p.add_argument('--request-id',help='unique UUID for a redemption attempt')
    a=p.parse_args()
    if a.command in ('install','uninstall'):
        from install import manage
        manage(a.command); return
    if a.command in ('resets','reset'):
        if not a.provider: p.error('a provider is required')
        if a.command=='reset' and not a.kind: p.error('--kind weekly, fable, or full is required')
        if a.command=='resets' and (a.execute or a.kind or a.request_id): p.error('resets only lists inventory')
        from resets import ClaudeRateLimited,inventory,redeem
        try:
            data=inventory(a.provider) if a.command=='resets' else redeem(a.provider,a.kind,a.execute,a.request_id)
        except ClaudeRateLimited as e:
            data=dict(provider='claude',outcome='error',reason=str(e),http_status=429)
            if e.retry_after_seconds is not None: data['retry_after_seconds']=e.retry_after_seconds
        except (FormatError,OSError) as e:
            data=dict(provider=a.provider,outcome='error',reason=str(e) if isinstance(e,FormatError) else 'local reset state could not be read or written; inspect usage before retrying')
        print(json.dumps(data,indent=2) if a.json else '\n'.join(k+': '+(json.dumps(v) if isinstance(v,(list,dict)) else str(v)) for k,v in data.items()))
        if data.get('outcome') in ('error','unknown'): raise SystemExit(1)
        return
    if a.provider or a.kind or a.execute or a.request_id: p.error('reset flags require the reset command')
    from cli_sources import live_usage
    data=live_usage(pathlib.Path.home()); print(json.dumps(data,indent=2) if a.json else render(data))
if __name__=='__main__': main()
