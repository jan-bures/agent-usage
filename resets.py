"""Explicit redemption of existing banked resets. Never buys credits."""
import contextlib, datetime as dt, json, math, os, pathlib, subprocess, time, re, urllib.error, urllib.request, uuid
from email.utils import parsedate_to_datetime
from agent_usage import FormatError, local, number, stamp
from cli_sources import codex_rpc, codex_usage, claude_usage
ROOT=pathlib.Path(__file__).resolve().parent
LIMITS={'five_hour','seven_day','seven_day_overage_included','seven_day_opus','seven_day_sonnet','seven_day_cowork','seven_day_omelette','seven_day_oauth_apps'}

def identifier(value):
    if not isinstance(value,str): raise FormatError('invalid identifier')
    try: return str(uuid.UUID(value))
    except ValueError: raise FormatError('invalid identifier') from None

def integer(value):
    if isinstance(value,bool) or not isinstance(value,int) or value<0: raise FormatError('invalid reset count')
    return value

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None

def retry_after_seconds(value):
    if not isinstance(value,str) or len(value)>128: return None
    value=value.strip()
    if re.fullmatch(r'[0-9]{1,10}',value): return int(value)
    try:
        when=parsedate_to_datetime(value)
        if when.tzinfo is None: when=when.replace(tzinfo=dt.timezone.utc)
        return max(0,math.ceil(when.timestamp()-time.time()))
    except (ValueError,TypeError,OverflowError,OSError): return None

class ClaudeRateLimited(FormatError):
    def __init__(self,headers):
        self.retry_after_seconds=retry_after_seconds(headers.get('Retry-After') if headers is not None else None)
        hint='no usable Retry-After; back off before checking again' if self.retry_after_seconds is None else f'Retry-After: {self.retry_after_seconds}s'
        super().__init__(f'Claude request rate limited (HTTP 429); {hint}; no automatic retry')

class Claude:
    def __init__(self):
        home=pathlib.Path(os.environ.get('CLAUDE_CONFIG_DIR',pathlib.Path.home()/'.claude'))
        try:
            # Credentials remain in this process; no refresh token is used or written.
            d=json.loads((home/'.credentials.json').read_text(encoding='utf-8'))['claudeAiOauth']
            self.token=d['accessToken']
            if not isinstance(self.token,str) or not self.token: raise ValueError()
            if number(d['expiresAt'])/1000<=time.time(): raise FormatError('Claude login expired; run Claude Code to refresh it')
            p=subprocess.run(['claude','--version'],capture_output=True,text=True,timeout=10)
            import re
            self.version=p.stdout.split()[0]
            if not re.fullmatch(r'\d+\.\d+\.\d+',self.version): raise ValueError()
        except FormatError: raise
        except (OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError): raise FormatError('Claude stored login unavailable or format changed') from None
        self.http=urllib.request.build_opener(NoRedirect())
    def request(self,path,body=None):
        # No configurable host and no redirects: bearer never leaves this origin.
        req=urllib.request.Request('https://api.anthropic.com'+path,data=json.dumps(body).encode() if body is not None else None,headers={'Authorization':'Bearer '+self.token,'anthropic-beta':'oauth-2025-04-20','User-Agent':'claude-cli/'+self.version+' (external, cli)','Content-Type':'application/json'})
        try:
            with self.http.open(req,timeout=20) as response:
                data=response.read(2_000_001)
            if len(data)>2_000_000: raise FormatError('Claude response too large')
            d=json.loads(data)
            if not isinstance(d,dict): raise ValueError()
            return d
        except urllib.error.HTTPError as e:
            with e:
                if e.code==429: raise ClaudeRateLimited(e.headers) from None
                raise FormatError('Claude request rejected (HTTP '+str(e.code)+'); no automatic retry') from None
        except (OSError,ValueError): raise FormatError('Claude request failed or response changed; no automatic retry') from None
    def grants(self):
        return parse_grants(self.request('/api/oauth/usage?cedar_ember=1&skip_spend=1'))
    def redeem(self,g,request_id):
        # Resolve organization from this bearer, never from stale cached account config.
        p=self.request('/api/oauth/profile')
        try: org=identifier(p['organization']['uuid'])
        except (KeyError,TypeError): raise FormatError('Claude profile format changed') from None
        return self.request('/api/organizations/'+org+'/reset_rate_limits',dict(program='cedar_ember',grant_id=g['id'],request_id=request_id))

def parse_grants(data,now=None):
    now=time.time() if now is None else now
    try: block=data['cedar_ember']; grants=block['grants']; eligible=block['eligible']
    except (KeyError,TypeError): raise FormatError('Claude reset inventory missing or format changed') from None
    if not isinstance(grants,list) or type(eligible) is not bool: raise FormatError('Claude reset inventory format changed')
    result=[]
    for g in grants:
        if not isinstance(g,dict): raise FormatError('Claude grant format changed')
        try:
            gid=g['id']
            if not isinstance(gid,str) or not re.fullmatch(r'[a-z0-9_-]{1,40}',gid): raise FormatError('invalid Claude grant identifier')
            left=integer(g['resets_left']); clears=g['clears']; back=g['gives_back_weekly']
            if not isinstance(clears,list) or not clears or any(not isinstance(x,str) or x not in LIMITS for x in clears): raise FormatError('unrecognized Claude reset scope')
            if any(type(g[k]) is not bool for k in ('gives_back_weekly','usable_now','paused')): raise FormatError('Claude grant flags changed')
            kind='weekly' if 'seven_day' in clears else 'fable' if back and 'seven_day_overage_included' in clears else 'session' if clears==['five_hour'] else 'unknown'
            expiry=stamp(g['ends_at']) if g.get('ends_at') else None
            starts=stamp(g['starts_at']) if g.get('starts_at') else None
            usable=eligible and g['usable_now'] and not g['paused'] and left>0 and expiry is not None and expiry>now and (starts is None or starts<=now)
            result.append(dict(id=gid,kind=kind,remaining=left,usable=usable,expires_local=local(expiry) if expiry else None,clears=clears,gives_back_weekly=back))
        except (KeyError,TypeError): raise FormatError('Claude required grant field missing') from None
    if len({g['id'] for g in result})!=len(result): raise FormatError('duplicate Claude reset grant')
    return result

def public_grants(grants):
    return [{k:v for k,v in g.items() if k!='id'} for g in grants]

def codex_inventory():
    d=codex_rpc('account/rateLimits/read',dict(excludeResetCreditDetails=True))
    try: count=integer(d['rateLimitResetCredits']['availableCount'])
    except (KeyError,TypeError): raise FormatError('Codex reset inventory unavailable or format changed') from None
    return dict(provider='codex',available=count)

def inventory(provider):
    if provider=='codex': return codex_inventory()
    return dict(provider='claude',grants=public_grants(Claude().grants()))

@contextlib.contextmanager
def redemption_lock():
    cache=ROOT/'cache'; cache.mkdir(exist_ok=True); path=cache/'reset.lock'
    try: fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY)
    except FileExistsError: raise FormatError('another reset is running, or a previous run crashed; inspect usage before removing cache/reset.lock') from None
    try: yield
    finally: os.close(fd); path.unlink(missing_ok=True)

def journal(request_id,provider,kind):
    folder=ROOT/'cache/reset-attempts'; folder.mkdir(parents=True,exist_ok=True)
    path=folder/(request_id+'.json')
    try:
        with path.open('x',encoding='utf-8') as f: json.dump(dict(provider=provider,kind=kind,started_at=local(time.time())),f)
    except FileExistsError: raise FormatError('request ID already attempted; inspect usage before making another reset attempt') from None
    return path

def clear_pace():
    (ROOT/'cache').mkdir(exist_ok=True)
    (ROOT/'cache/pace-reset-at').write_text(str(time.time()),encoding='ascii')
    (ROOT/'cache/observations.json').unlink(missing_ok=True)

def redeem(provider,kind,execute=False,request_id=None):
    if provider not in ('claude','codex') or (provider=='claude' and kind not in ('weekly','fable')) or (provider=='codex' and kind!='full'): raise FormatError('choose Claude weekly/fable, or Codex full')
    if execute and request_id is None: raise FormatError('--execute requires a new --request-id UUID; reuse it to prevent accidental repeat attempts')
    if request_id is not None: request_id=identifier(request_id)
    with redemption_lock():
        client=None; grant=None
        if provider=='claude':
            client=Claude(); grants=client.grants()
            available=[g for g in grants if g['kind']==kind and g['usable']]
            if not available: return dict(provider=provider,kind=kind,outcome='no_usable_reset',grants=public_grants(grants))
            grant=min(available,key=lambda g:stamp(g['expires_local']))
            preview=dict(provider=provider,kind=kind,outcome='dry_run',selected={k:v for k,v in grant.items() if k!='id'})
        else:
            info=codex_inventory()
            if info['available']==0: return dict(provider=provider,kind=kind,outcome='no_usable_reset',available=0)
            preview=dict(provider=provider,kind=kind,outcome='dry_run',available=info['available'])
        if not execute: return preview
        attempt=journal(request_id,provider,kind)
        # Invalidate history even if the request's outcome becomes uncertain.
        clear_pace()
        try:
            if provider=='claude':
                raw=client.redeem(grant,request_id); outcome=raw.get('result')
                if outcome not in ('reset','already_used','not_limited','cooldown','ineligible','unavailable'): raise FormatError('Claude redemption response changed')
            else:
                raw=codex_rpc('account/rateLimitResetCredit/consume',dict(idempotencyKey=request_id)); outcome=raw.get('outcome') if isinstance(raw,dict) else None
                if outcome not in ('reset','nothingToReset','noCredit','alreadyRedeemed'): raise FormatError('Codex redemption response changed')
        except FormatError:
            # A timeout can follow a successful reset. Never repeat automatically.
            return dict(provider=provider,kind=kind,outcome='unknown',reason='redemption attempted; response unavailable or changed. Inspect usage; do not spend another reset to test it')
        attempt.write_text(json.dumps(dict(provider=provider,kind=kind,outcome=outcome,finished_at=local(time.time()))),encoding='utf-8')
        usage=claude_usage() if provider=='claude' else codex_usage()
        return dict(provider=provider,kind=kind,outcome=outcome,usage_after=usage)
