import contextlib,io,json,pathlib,tempfile,unittest,urllib.error
from email.message import Message
from unittest.mock import patch,Mock
import agent_usage,resets
ClaudeType=resets.Claude
from agent_usage import FormatError

def grant(kind='weekly',**changes):
    d=dict(id='synthetic_grant',resets_left=1,clears=['seven_day','seven_day_overage_included'] if kind=='weekly' else ['seven_day_overage_included'],gives_back_weekly=kind=='fable',usable_now=True,paused=False,ends_at='2099-01-01T00:00:00Z')
    d.update(changes); return d

def inventory(*grants): return dict(cedar_ember=dict(eligible=True,grants=list(grants)))

class ResetTests(unittest.TestCase):
 def setUp(self):
    self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
    p=patch('resets.ROOT',pathlib.Path(self.tmp.name));p.start();self.addCleanup(p.stop)
    self.client=Mock();self.client.grants.return_value=resets.parse_grants(inventory(grant(),grant('fable',id='fable_grant')))
    p=patch('resets.Claude',return_value=self.client);p.start();self.addCleanup(p.stop)
 def test_scope_distinction(self):
    gs=self.client.grants()
    self.assertEqual([g['kind'] for g in gs],['weekly','fable'])
    self.assertTrue(gs[1]['gives_back_weekly'])
 def test_preview_never_posts(self):
    r=resets.redeem('claude','fable')
    self.assertEqual(r['selected']['kind'],'fable');self.client.redeem.assert_not_called()
    self.assertNotIn('id',r['selected'])
 def test_explicit_execute_required(self):
    with self.assertRaises(FormatError):resets.redeem('claude','weekly',True)
    self.client.redeem.assert_not_called()
 def test_unknown_scope_rejected(self):
    with self.assertRaises(FormatError):resets.parse_grants(inventory(grant(clears=['new_limit'])))
 def test_invalid_bool_count(self):
    with self.assertRaises(FormatError):resets.parse_grants(inventory(grant(resets_left=True)))
 def test_expired_grant_not_usable(self):
    self.assertFalse(resets.parse_grants(inventory(grant(ends_at='2000-01-01T00:00:00Z')))[0]['usable'])
 def test_no_fallback_to_weekly(self):
    self.client.grants.return_value=resets.parse_grants(inventory(grant()))
    self.assertEqual(resets.redeem('claude','fable')['outcome'],'no_usable_reset')
    self.client.redeem.assert_not_called()
 def test_paused(self):
    self.assertFalse(resets.parse_grants(inventory(grant(paused=True)))[0]['usable'])
 def test_malformed_identifier(self):
    with self.assertRaises(FormatError):resets.redeem('claude','weekly',True,'../bad')
 def test_one_attempt_and_cache_invalidated(self):
    nonce='00000000-0000-4000-8000-000000000001'
    cache=resets.ROOT/'cache';cache.mkdir();(cache/'observations.json').write_text('[]')
    self.client.redeem.return_value=dict(result='reset')
    with patch('resets.claude_usage',return_value=dict(status='known',windows=[])):
      r=resets.redeem('claude','fable',True,nonce)
    self.assertEqual(r['outcome'],'reset');self.assertFalse((cache/'observations.json').exists())
    self.assertEqual(self.client.redeem.call_args.args[0]['kind'],'fable')
    with self.assertRaises(FormatError):resets.redeem('claude','fable',True,nonce)
    self.assertEqual(self.client.redeem.call_count,1)
 def test_timeout_never_retries(self):
    self.client.redeem.side_effect=FormatError('synthetic failure')
    r=resets.redeem('claude','weekly',True,'00000000-0000-4000-8000-000000000002')
    self.assertEqual(r['outcome'],'unknown');self.assertEqual(self.client.redeem.call_count,1)
 def test_codex_dry_run(self):
    with patch('resets.codex_rpc',return_value=dict(rateLimitResetCredits=dict(availableCount=3))) as rpc:
      self.assertEqual(resets.redeem('codex','full')['outcome'],'dry_run')
      self.assertEqual([c.args[0] for c in rpc.call_args_list],['account/rateLimits/read'])
 def test_codex_consume_and_readback(self):
    with patch('resets.codex_rpc',side_effect=[dict(rateLimitResetCredits=dict(availableCount=1)),dict(outcome='reset')]) as rpc,patch('resets.codex_usage',return_value=dict(status='known')):
      r=resets.redeem('codex','full',True,'00000000-0000-4000-8000-000000000003')
      self.assertEqual(r['outcome'],'reset');self.assertEqual(rpc.call_args.args[0],'account/rateLimitResetCredit/consume')
      self.assertIn('idempotencyKey',rpc.call_args.args[1])
 def test_no_codex_fable(self):
    with self.assertRaises(FormatError):resets.redeem('codex','fable')
 def test_lock_excludes_concurrent_redemption(self):
    with resets.redemption_lock():
      with self.assertRaises(FormatError):
        with resets.redemption_lock():pass
 def test_profile_request_precedes_claim(self):
    c=object.__new__(ClaudeType);c.request=Mock(side_effect=[dict(organization=dict(uuid='00000000-0000-4000-8000-000000000005')),dict(result='reset')])
    c.redeem(dict(id='synthetic_grant'),'00000000-0000-4000-8000-000000000004')
    self.assertEqual(c.request.call_args_list[0].args,('/api/oauth/profile',))
    self.assertEqual(c.request.call_args.args[1]['program'],'cedar_ember')
 def test_redirect_blocked(self):
    self.assertIsNone(resets.NoRedirect().redirect_request(None,None,302,'',{},'https://example.invalid'))

class ClaudeHTTPTests(unittest.TestCase):
 def test_inventory_429_reports_only_safe_metadata_and_never_retries(self):
    c=object.__new__(ClaudeType);c.token='synthetic-token';c.version='2.1.329';c.http=Mock()
    for retry_after,seconds in [('120',120),('Fri, 20 Nov 2026 03:31:00 GMT',60),('synthetic-private-value',None),(None,None)]:
      with self.subTest(seconds=seconds):
        headers=Message();headers['Set-Cookie']='synthetic-cookie'
        if retry_after is not None: headers['Retry-After']=retry_after
        c.http.reset_mock()
        c.http.open.side_effect=urllib.error.HTTPError('https://example.invalid',429,'synthetic-server-reason',headers,io.BytesIO(b'synthetic-private-body'))
        output=io.StringIO()
        with patch('resets.Claude',return_value=c),patch('resets.time.time',return_value=1795145400),patch('agent_usage.sys.argv',['agent-usage','resets','claude','--json']),contextlib.redirect_stdout(output):
          with self.assertRaises(SystemExit) as exc: agent_usage.main()
        self.assertEqual(exc.exception.code,1)
        result=json.loads(output.getvalue())
        self.assertEqual((result['provider'],result['outcome'],result['http_status']),('claude','error',429))
        if seconds is None: self.assertNotIn('retry_after_seconds',result)
        else: self.assertEqual(result['retry_after_seconds'],seconds)
        self.assertNotIn('synthetic-',output.getvalue())
        c.http.open.assert_called_once()
        self.assertEqual(c.http.open.call_args.args[0].get_method(),'GET')

class PaceGenerationTests(unittest.TestCase):
 def test_old_history_cannot_cross_reset(self):
    import cli_sources,time
    with tempfile.TemporaryDirectory() as t:
      root=pathlib.Path(t);cache=root/'cache';cache.mkdir();now=time.time()
      (cache/'pace-reset-at').write_text(str(now-100))
      w=dict(window='weekly',window_minutes=10080,status='known',used_percent=10,reset_local='2099-01-01T00:00:00+00:00',pace='unknown')
      (cache/'observations.json').write_text(json.dumps([dict(key=['claude','weekly',w['reset_local']],t=now-200,used=5)]))
      with patch('cli_sources.__file__',str(root/'cli_sources.py')),patch('cli_sources.claude_usage',return_value=dict(provider='claude',windows=[w])),patch('cli_sources.codex_usage',return_value=dict(provider='codex',windows=[])),patch('cli_sources.antigravity_usage',return_value=dict(provider='antigravity',windows=[])),patch('cli_sources.opencode_go_usage',return_value=dict(provider='opencode-go',windows=[])),patch('cli_sources.devin_usage',return_value=dict(provider='devin',windows=[])):
        result=cli_sources.live_usage(root)
      self.assertEqual(result[0]['windows'][0]['pace'],'unknown')
 def test_inflight_query_does_not_repopulate_history(self):
    import cli_sources
    with tempfile.TemporaryDirectory() as t:
      root=pathlib.Path(t);cache=root/'cache';cache.mkdir()
      def usage():
        (cache/'pace-reset-at').write_text('123')
        return dict(provider='claude',windows=[])
      with patch('cli_sources.__file__',str(root/'cli_sources.py')),patch('cli_sources.claude_usage',side_effect=usage),patch('cli_sources.codex_usage',return_value=dict(provider='codex',windows=[])),patch('cli_sources.antigravity_usage',return_value=dict(provider='antigravity',windows=[])),patch('cli_sources.opencode_go_usage',return_value=dict(provider='opencode-go',windows=[])),patch('cli_sources.devin_usage',return_value=dict(provider='devin',windows=[])):
        cli_sources.live_usage(root)
      self.assertFalse((cache/'observations.json').exists())
