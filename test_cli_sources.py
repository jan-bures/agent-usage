import datetime as dt,io,json,os,pathlib,subprocess,tempfile,unittest,urllib.error
from unittest.mock import patch,Mock
from agent_usage import render
from cli_sources import _NoRedirect,antigravity_env,antigravity_executable,antigravity_usage,devin_credentials_path,devin_usage,grok_usage,opencode_executable,opencode_go_usage,parse_antigravity,parse_claude,parse_codex,parse_devin,parse_grok,parse_opencode_go,FormatError
class CLITests(unittest.TestCase):
 def test_claude(self):
  with patch('cli_sources.reset_time',return_value=4000):
   r=parse_claude('Current session: 0% used\nCurrent week (all models): 60% used · day 7 of 7 · resets Nov 19, 9:59am (Europe/Prague)\nCurrent week (Fable): 2% used · resets Nov 19, 9:59am (Europe/Prague)',2000)
  self.assertEqual([w['used_percent'] for w in r['windows']],[0,60,2])
  self.assertIsNone(r['windows'][0]['reset_local'])
  self.assertIsNotNone(r['windows'][1]['reset_local'])
  self.assertIsNotNone(r['windows'][2]['reset_local'])
 def test_claude_format(self):
  with self.assertRaises(FormatError):parse_claude('Current week (all models): sixty percent',2000)
 def test_private_output_excluded(self):
  r=parse_codex(dict(accountId='synthetic-private',rateLimits=dict(primary=dict(usedPercent=18,windowDurationMins=10080,resetsAt=4000))),2000)
  self.assertNotIn('synthetic-private',str(r))
 def test_invalid_percent(self):
  with self.assertRaises(FormatError):parse_codex(dict(rateLimits=dict(primary=dict(usedPercent=101,windowDurationMins=300,resetsAt=4000))),2000)
 def test_missing_reset(self):
  with self.assertRaises(FormatError):parse_codex(dict(rateLimits=dict(primary=dict(usedPercent=18))),2000)
 def test_no_windows(self):
  with self.assertRaises(FormatError):parse_codex(dict(rateLimits={}),2000)


class AntigravityTests(unittest.TestCase):
    def quota_report(self):
        return {
            'status': 'SUCCESS',
            'response': 'private diagnostic text',
            'command': {'name': 'usage', 'data': {'groups': [
                {'name': 'Gemini Models', 'buckets': [
                    {'window': '5h', 'remaining_fraction': 0.875, 'reset_time': '2026-11-22T12:00:00Z'},
                    {'window': 'weekly', 'remaining_fraction': 1},
                ]},
                {'name': 'Gemini 4 Argon', 'buckets': [
                    {'window': 'weekly', 'remaining_fraction': 0, 'reset_time': '2026-11-26T12:00:00Z'},
                ]},
            ]}},
        }

    def test_quota_groups_and_missing_reset(self):
        now = dt.datetime(2026, 11, 22, 11, tzinfo=dt.timezone.utc).timestamp()
        result = parse_antigravity(self.quota_report(), now)
        windows = result['windows']
        self.assertEqual(result['provider'], 'antigravity')
        self.assertEqual(result['status'], 'known')
        self.assertEqual([w['window_minutes'] for w in windows], [300, 10080, 10080])
        self.assertEqual([w['used_percent'] for w in windows], [12.5, 0, 100])
        self.assertEqual(windows[0]['remaining_seconds'], 3600)
        self.assertIsNone(windows[1]['reset_local'])
        self.assertEqual(windows[2]['pace'], 'exhausted')
        self.assertIn('Gemini Models (weekly): 0% used; reset unknown', render([result]))
        self.assertNotIn('private diagnostic text', json.dumps(result))

    def test_render_formats_fractional_agy_percentages(self):
        now = dt.datetime(2026, 11, 22, 11, tzinfo=dt.timezone.utc).timestamp()
        report = self.quota_report()
        report['command']['data']['groups'][0]['buckets'][0]['remaining_fraction'] = 0.8041417
        report['command']['data']['groups'][0]['buckets'][1]['remaining_fraction'] = 0.0004
        text = render([parse_antigravity(report, now)])
        self.assertIn('Gemini Models (5h): 19.6% used', text)
        self.assertIn('Gemini Models (weekly): 99.9% used', text)
        self.assertIn('Gemini 4 Argon (weekly): 100% used; reset ', text)
        self.assertNotIn('pace exhausted; need two observations', text)

    def test_one_invalid_bucket_does_not_hide_valid_quota(self):
        report = self.quota_report()
        report['command']['data']['groups'][0]['buckets'][0]['remaining_fraction'] = True
        result = parse_antigravity(report, 2000)
        self.assertEqual([w['status'] for w in result['windows']], ['unknown', 'known', 'known'])

    def test_model_response_is_not_a_quota_report(self):
        with self.assertRaises(FormatError):
            parse_antigravity({'status': 'SUCCESS', 'response': '100% available'}, 2000)

    @patch('cli_sources.subprocess.run')
    @patch('cli_sources.shutil.which', return_value='agy')
    def test_old_cli_never_receives_slash_command(self, which, run):
        run.return_value = subprocess.CompletedProcess(['agy'], 0, stdout=b'1.5.13\n')
        self.assertEqual(antigravity_usage()['status'], 'unknown')
        self.assertEqual([call.args[0] for call in run.call_args_list], [['agy', '--version']])

    @patch('cli_sources.time.time', return_value=2000)
    @patch('cli_sources.subprocess.Popen')
    @patch('cli_sources.subprocess.run')
    @patch('cli_sources.shutil.which', return_value='agy')
    def test_current_cli_returns_quota_report(self, which, run, popen, clock):
        run.return_value = subprocess.CompletedProcess(['agy'], 0, stdout=b'1.5.14\n')
        proc = Mock()
        proc.args = ['agy', '--settings', '{"disableSlashCommands":false}', '--log-file', os.devnull, '-p', '/usage', '--output-format', 'json']
        proc.stdout = io.BytesIO(json.dumps(self.quota_report()).encode())
        proc.stderr = io.BytesIO(b'')
        proc.returncode = 0
        proc.poll.return_value = 0
        proc.wait.return_value = 0
        popen.return_value = proc
        self.assertEqual(antigravity_usage()['status'], 'known')
        command = popen.call_args.args[0]
        self.assertIn('{"disableSlashCommands":false}', command)
        self.assertEqual(command[-4:], ['-p', '/usage', '--output-format', 'json'])

    @patch('cli_sources.subprocess.Popen')
    @patch('cli_sources.subprocess.run')
    @patch('cli_sources.shutil.which', return_value='agy')
    def test_unauthenticated_cli_fails_fast_without_leaking_stderr(self, which, run, popen):
        run.return_value = subprocess.CompletedProcess(['agy'], 0, stdout=b'1.5.20\n')
        proc = Mock()
        proc.stdout = io.BytesIO(b'')
        proc.stderr = io.BytesIO(b'Authentication required. Please visit the URL to log in:\n  https://example.invalid/?state=synthetic-secret\n')
        proc.returncode = 1
        proc.poll.return_value = 1
        proc.wait.return_value = 1
        popen.return_value = proc
        result = antigravity_usage()
        self.assertEqual(result['status'], 'unknown')
        self.assertIn('not signed in', result['reason'])
        self.assertNotIn('synthetic-secret', json.dumps(result))
        proc.terminate.assert_called()

    def test_antigravity_env_strips_nested_acp_vars_but_keeps_custom_cli_home(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            acp_home = root / 'acp_provider'
            (acp_home / 'antigravity-acp').mkdir(parents=True)
            cleaned = antigravity_env({
                'PATH': 'ok',
                'GEMINI_HOME': str(acp_home),
                'ANTIGRAVITY_AGENT': '1',
                'ANTIGRAVITY_APP_DATA_DIR': str(acp_home / 'antigravity-acp'),
                'AGY_ACP_FORCE_FILE_STORAGE': '1',
            })
            self.assertEqual(cleaned, {'PATH': 'ok'})

            cli_home = root / 'custom_cli'
            (cli_home / 'antigravity-cli').mkdir(parents=True)
            preserved = antigravity_env({
                'PATH': 'ok',
                'GEMINI_HOME': str(cli_home),
                'ANTIGRAVITY_AGENT': '1',
            })
            self.assertEqual(preserved, {'PATH': 'ok', 'GEMINI_HOME': str(cli_home)})

    def test_antigravity_executable_checks_t3code_home(self):
        with tempfile.TemporaryDirectory() as tmp:
            t3_home = pathlib.Path(tmp) / 'custom_t3'
            rel = 'a' * 64
            managed = t3_home / 'tools/antigravity-acp/win32-x64'
            exe = managed / 'versions' / rel / 'agy.exe'
            exe.parent.mkdir(parents=True)
            exe.write_bytes(b'')
            (managed / 'active.json').write_text(json.dumps({'releaseId': rel}), encoding='utf-8')
            with patch('cli_sources.shutil.which', return_value=None), \
                 patch('cli_sources.os.name', 'nt'), \
                 patch('cli_sources.platform.machine', return_value='AMD64'), \
                 patch.dict('cli_sources.os.environ', {'LOCALAPPDATA': str(pathlib.Path(tmp) / 'empty'), 'T3CODE_HOME': str(t3_home)}, clear=False):
                self.assertEqual(antigravity_executable(pathlib.Path(tmp) / 'home'), str(exe))


class OpenCodeGoTests(unittest.TestCase):
    def usage_report(self):
        return {
            'location': {'directory': '/private/workspace/path'},
            'data': {
                'workspace': {
                    'id': 'org_synthetic_private',
                    'name': 'Private Workspace',
                    'usageURL': 'https://opencode.ai/console/org_synthetic_private/activity/overview',
                },
                'go': {
                    'rolling': {'percent': 12, 'limited': False, 'resetsAt': 1796544588000},
                    'weekly': {'percent': 99, 'limited': True, 'resetsAt': 1796601600000},
                    'monthly': {'percent': 45.5, 'limited': False, 'resetsAt': 1799202230000},
                },
                'budgets': [{'id': 'budget_secret', 'limit': 50, 'spent': 10}],
            },
        }

    def test_parses_windows_and_excludes_private_fields(self):
        now = 1796530000
        result = parse_opencode_go(self.usage_report(), now)
        windows = result['windows']
        self.assertEqual(result['provider'], 'opencode-go')
        self.assertEqual(result['status'], 'known')
        self.assertEqual([w['window'] for w in windows], ['5h', 'weekly', 'monthly'])
        self.assertEqual([w['window_minutes'] for w in windows], [300, 10080, None])
        self.assertEqual([w['used_percent'] for w in windows], [12, 99, 45.5])
        self.assertEqual(windows[0]['remaining_seconds'], 14588)
        self.assertEqual(windows[1]['pace'], 'exhausted')
        self.assertNotIn('pace_reason', windows[1])
        rendered = render([result])
        self.assertIn('opencode-go: known', rendered)
        self.assertIn('5h: 12% used; reset ', rendered)
        self.assertIn('weekly: 99% used; reset ', rendered)
        self.assertIn('monthly: 45.5% used; reset ', rendered)
        serialized = json.dumps(result)
        for secret in ('org_synthetic_private', 'Private Workspace', '/private/workspace/path', 'budget_secret'):
            self.assertNotIn(secret, serialized)

    def test_null_data_reports_not_signed_in(self):
        result = parse_opencode_go({'location': {'directory': '/tmp'}, 'data': None}, 1796530000)
        self.assertEqual(result['status'], 'unknown')
        self.assertIn('not signed in', result['reason'])

    def test_missing_go_reports_no_subscription(self):
        report = self.usage_report()
        report['data'].pop('go')
        result = parse_opencode_go(report, 1796530000)
        self.assertEqual(result['status'], 'unknown')
        self.assertIn('OpenCode Go', result['reason'])

    def test_invalid_fields_fail_closed(self):
        now = 1796530000
        with self.assertRaises(FormatError):
            parse_opencode_go({'location': {}}, now)
        for mutator in (
            lambda r: r['data']['go']['rolling'].__setitem__('percent', 101),
            lambda r: r['data']['go']['rolling'].__setitem__('percent', True),
            lambda r: r['data']['go']['weekly'].__setitem__('limited', 'yes'),
            lambda r: r['data']['go']['monthly'].__setitem__('resetsAt', now * 1000),
            lambda r: r['data']['go'].pop('weekly'),
        ):
            report = self.usage_report()
            mutator(report)
            with self.assertRaises(FormatError):
                parse_opencode_go(report, now)

    def test_opencode_executable_unwraps_npm_cmd_and_checks_home_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            npm_dir = root / 'npm'
            cmd_shim = npm_dir / 'opencode.cmd'
            bundled = npm_dir / 'node_modules/@opencode/cli/bin/opencode.exe'
            cmd_shim.parent.mkdir(parents=True)
            cmd_shim.write_text('@echo off\n', encoding='utf-8')
            bundled.parent.mkdir(parents=True)
            bundled.write_bytes(b'')
            with patch('cli_sources.os.name', 'nt'), \
                 patch('cli_sources.shutil.which', side_effect=[None, str(cmd_shim)]):
                self.assertEqual(opencode_executable(root / 'home'), str(bundled))

            fallback = root / 'home/.opencode/bin/opencode.exe'
            fallback.parent.mkdir(parents=True)
            fallback.write_bytes(b'')
            with patch('cli_sources.os.name', 'nt'), \
                 patch('cli_sources.shutil.which', return_value=None):
                self.assertEqual(opencode_executable(root / 'home'), str(fallback))

    @patch('cli_sources.time.time', return_value=1796530000)
    @patch('cli_sources.subprocess.run')
    @patch('cli_sources.opencode_executable', return_value='opencode')
    def test_usage_invocation_and_sanitized_errors(self, exe, run, clock):
        run.return_value = subprocess.CompletedProcess(
            ['opencode'], 0, stdout=json.dumps(self.usage_report()).encode(), stderr=b'',
        )
        result = opencode_go_usage()
        self.assertEqual(result['status'], 'known')
        self.assertEqual(
            run.call_args.args[0],
            ['opencode', 'api', '--standalone', 'GET', '/api/experimental/usage/limits'],
        )

        run.return_value = subprocess.CompletedProcess(
            ['opencode'], 1, stdout=b'', stderr=b'Bearer synthetic-secret-token HTTP 401',
        )
        failed = opencode_go_usage()
        self.assertEqual(failed['status'], 'unknown')
        self.assertNotIn('synthetic-secret-token', json.dumps(failed))

        run.return_value = subprocess.CompletedProcess(
            ['opencode'], 0, stdout=b'<!doctype html><html>secret-html</html>', stderr=b'',
        )
        html = opencode_go_usage()
        self.assertEqual(html['status'], 'unknown')
        self.assertNotIn('secret-html', json.dumps(html))

        run.side_effect = subprocess.TimeoutExpired(['opencode'], 25)
        timed_out = opencode_go_usage()
        self.assertEqual(timed_out['status'], 'unknown')
        self.assertIn('timed out', timed_out['reason'])


class DevinTests(unittest.TestCase):
    def status_report(self):
        return {
            'userStatus': {
                'name': 'Synthetic Private Name',
                'email': 'synthetic@example.invalid',
                'teamId': 'devin-team$synthetic-private',
                'planStatus': {
                    'planInfo': {
                        'planName': 'Pro',
                        'billingStrategy': 'BILLING_STRATEGY_QUOTA',
                    },
                    'dailyQuotaRemainingPercent': 83,
                    'weeklyQuotaRemainingPercent': 88,
                    'dailyQuotaResetAtUnix': '1796544000',
                    'weeklyQuotaResetAtUnix': '1796601600',
                    'overageBalanceMicros': '123456',
                },
            }
        }

    def test_parses_daily_weekly_and_excludes_private_fields(self):
        now = 1796530000
        result = parse_devin(self.status_report(), now)
        windows = result['windows']
        self.assertEqual(result['provider'], 'devin')
        self.assertEqual(result['status'], 'known')
        self.assertEqual([w['window'] for w in windows], ['daily', 'weekly'])
        self.assertEqual([w['window_minutes'] for w in windows], [1440, 10080])
        self.assertEqual([w['used_percent'] for w in windows], [17, 12])
        self.assertEqual(windows[0]['remaining_seconds'], 14000)
        rendered = render([result])
        self.assertIn('devin: known', rendered)
        self.assertIn('daily: 17% used; reset ', rendered)
        self.assertIn('weekly: 12% used; reset ', rendered)
        serialized = json.dumps(result)
        for secret in ('Synthetic Private Name', 'synthetic@example.invalid', 'devin-team$synthetic-private', '123456'):
            self.assertNotIn(secret, serialized)

    def test_omitted_zero_remaining_on_quota_plan_means_exhausted(self):
        report = self.status_report()
        report['userStatus']['planStatus'].pop('dailyQuotaRemainingPercent')
        result = parse_devin(report, 1796530000)
        self.assertEqual(result['windows'][0]['used_percent'], 100)
        self.assertEqual(result['windows'][0]['pace'], 'exhausted')
        self.assertNotIn('pace_reason', result['windows'][0])

    def test_hidden_windows_and_non_quota_plan(self):
        report = self.status_report()
        report['userStatus']['planStatus']['planInfo']['hideDailyQuota'] = True
        result = parse_devin(report, 1796530000)
        self.assertEqual([w['window'] for w in result['windows']], ['weekly'])

        credits_plan = {
            'userStatus': {
                'planStatus': {
                    'planInfo': {'billingStrategy': 'BILLING_STRATEGY_CREDITS'},
                }
            }
        }
        non_quota = parse_devin(credits_plan, 1796530000)
        self.assertEqual(non_quota['status'], 'unknown')
        self.assertIn('percentage quota', non_quota['reason'])

    def test_invalid_fields_fail_closed(self):
        now = 1796530000
        with self.assertRaises(FormatError):
            parse_devin({}, now)
        for mutator in (
            lambda r: r['userStatus']['planStatus'].__setitem__('dailyQuotaRemainingPercent', 101),
            lambda r: r['userStatus']['planStatus'].__setitem__('dailyQuotaRemainingPercent', True),
            lambda r: r['userStatus']['planStatus'].__setitem__('dailyQuotaResetAtUnix', 'bad-ts'),
            lambda r: r['userStatus']['planStatus'].__setitem__('weeklyQuotaResetAtUnix', str(now)),
            lambda r: r['userStatus']['planStatus']['planInfo'].__setitem__('hideDailyQuota', 'yes'),
            lambda r: (
                r['userStatus']['planStatus'].pop('dailyQuotaRemainingPercent'),
                r['userStatus']['planStatus']['planInfo'].__setitem__('billingStrategy', 'BILLING_STRATEGY_UNKNOWN'),
            ),
        ):
            report = self.status_report()
            mutator(report)
            with self.assertRaises(FormatError):
                parse_devin(report, now)

    def test_devin_usage_credentials_origin_pinning_redirects_and_errors(self):
        self.assertIsNone(_NoRedirect().redirect_request(None, None, 302, 'Found', {}, 'https://evil.invalid'))
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            with patch('cli_sources.os.name', 'nt'), \
                 patch.dict('cli_sources.os.environ', {'APPDATA': str(root / 'roaming')}, clear=False):
                self.assertIsNone(devin_credentials_path(root / 'home'))
                missing = devin_usage(root / 'home')
                self.assertEqual(missing['status'], 'unknown')

                cred = root / 'roaming/devin/credentials.toml'
                cred.parent.mkdir(parents=True)
                cred.write_text(
                    'windsurf_api_key = "synthetic-devin-secret"\napi_server_url = "https://evil.invalid"\n',
                    encoding='utf-8',
                )
                with patch('cli_sources.urllib.request.build_opener') as build_opener:
                    rejected = devin_usage(root / 'home')
                    self.assertEqual(rejected['status'], 'unknown')
                    self.assertIn('custom API server URL', rejected['reason'])
                    self.assertNotIn('synthetic-devin-secret', json.dumps(rejected))
                    build_opener.assert_not_called()

                cred.write_text(
                    'windsurf_api_key = "synthetic-devin-secret"\napi_server_url = "https://server.codeium.com/"\n',
                    encoding='utf-8',
                )
                fake_resp = Mock()
                fake_resp.__enter__ = Mock(return_value=fake_resp)
                fake_resp.__exit__ = Mock(return_value=False)
                fake_resp.read.return_value = json.dumps(self.status_report()).encode('utf-8')
                fake_opener = Mock()
                fake_opener.open.return_value = fake_resp
                with patch('cli_sources.time.time', return_value=1796530000), \
                     patch('cli_sources.urllib.request.build_opener', return_value=fake_opener):
                    ok = devin_usage(root / 'home')
                self.assertEqual(ok['status'], 'known')
                req = fake_opener.open.call_args.args[0]
                self.assertEqual(req.full_url, 'https://server.codeium.com/exa.seat_management_pb.SeatManagementService/GetUserStatus')
                self.assertNotIn('synthetic-devin-secret', json.dumps(ok))

                fake_opener.open.side_effect = urllib.error.HTTPError(
                    req.full_url, 401, 'Unauthorized', {}, io.BytesIO(b'synthetic-devin-secret'),
                )
                with patch('cli_sources.urllib.request.build_opener', return_value=fake_opener):
                    unauth = devin_usage(root / 'home')
                self.assertEqual(unauth['status'], 'unknown')
                self.assertIn('expired or unauthorized', unauth['reason'])
                self.assertNotIn('synthetic-devin-secret', json.dumps(unauth))


class GrokTests(unittest.TestCase):
    def test_parses_weekly_and_rejects_invalid(self):
        now = dt.datetime(2026, 12, 18, 12, 0, tzinfo=dt.timezone.utc).timestamp()
        r = parse_grok({'status': 'ok', 'period': 'weekly', 'usedPercent': 45.25, 'resetsAt': '2026-12-18T16:44:40Z'}, now)
        self.assertEqual(r['provider'], 'grok-build')
        self.assertEqual(r['status'], 'known')
        self.assertEqual(r['windows'][0]['window'], 'weekly')
        self.assertEqual(r['windows'][0]['window_minutes'], 10080)
        self.assertAlmostEqual(r['windows'][0]['used_percent'], 45.25)
        self.assertEqual(r['windows'][0]['remaining_seconds'], 17080)
        with self.assertRaises(FormatError):
            parse_grok({'status': 'error', 'usedPercent': 10}, now)
        with self.assertRaises(FormatError):
            parse_grok({'status': 'ok'}, now)

    @patch('cli_sources.shutil.which', return_value=None)
    def test_missing_cli_returns_unknown(self, which):
        with tempfile.TemporaryDirectory() as tmp:
            r = grok_usage(pathlib.Path(tmp))
            self.assertEqual(r['status'], 'unknown')
            self.assertEqual(r['provider'], 'grok-build')


class ResetTests(unittest.TestCase):
 def test_whole_hour(self):
  from cli_sources import reset_time
  from zoneinfo import ZoneInfo
  with patch('cli_sources.ZoneInfo',return_value=dt.timezone.utc):
   now=dt.datetime(2026,11,15,tzinfo=dt.timezone.utc).timestamp()
   self.assertEqual(reset_time('Nov 19, 10am (Europe/Prague)',now),dt.datetime(2026,11,19,10,tzinfo=dt.timezone.utc).timestamp())
