import datetime as dt,unittest
from unittest.mock import patch
from cli_sources import parse_claude,parse_codex,FormatError
class CLITests(unittest.TestCase):
 def test_claude(self):
  with patch('cli_sources.reset_time',return_value=4000):
   r=parse_claude('Current week (all models): 60% used · resets Nov 19, 9:59am (Europe/Prague)\nCurrent week (Fable): 2% used · resets Nov 19, 9:59am (Europe/Prague)',2000)
  self.assertEqual([w['used_percent'] for w in r['windows']],[60,2])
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

class ResetTests(unittest.TestCase):
 def test_whole_hour(self):
  from cli_sources import reset_time
  from zoneinfo import ZoneInfo
  with patch('cli_sources.ZoneInfo',return_value=dt.timezone.utc):
   now=dt.datetime(2026,11,15,tzinfo=dt.timezone.utc).timestamp()
   self.assertEqual(reset_time('Nov 19, 10am (Europe/Prague)',now),dt.datetime(2026,11,19,10,tzinfo=dt.timezone.utc).timestamp())
