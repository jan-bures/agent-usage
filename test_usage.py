import json,tempfile,unittest
from pathlib import Path
from agent_usage import collect
class UsageTests(unittest.TestCase):
 def run_records(self,records,now=2000):
  with tempfile.TemporaryDirectory() as t:
   p=Path(t)/'.codex/sessions';p.mkdir(parents=True)
   (p/'rollout-test.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in records))
   return collect(Path(t),now)[1]
 def record(self,t,u,reset=4000):
  import datetime
  return dict(type='event_msg',timestamp=datetime.datetime.fromtimestamp(t,datetime.timezone.utc).isoformat(),payload=dict(type='token_count',rate_limits=dict(primary=dict(used_percent=u,window_minutes=300,resets_at=reset))))
 def test_pace(self):
  w=self.run_records([self.record(1800,10),self.record(2000,30)])['windows'][0]
  self.assertEqual(w['pace'],'runs_out_before_reset')
 def test_stale(self):
  self.assertEqual(self.run_records([self.record(100,10)])['windows'][0]['status'],'unknown')
 def test_reset_boundary(self):
  w=self.run_records([self.record(1800,90,3000),self.record(2000,10)])['windows'][0]
  self.assertEqual(w['pace'],'unknown')
 def test_invalid(self):
  self.assertEqual(self.run_records([self.record(2000,101)])['status'],'unknown')
 def test_missing(self): self.assertEqual(self.run_records([])['status'],'unknown')
 def test_zero_rate(self):
  w=self.run_records([self.record(1800,10),self.record(2000,10)])['windows'][0]
  self.assertEqual(w['pace'],'lasts_until_reset')
if __name__=='__main__':unittest.main()
