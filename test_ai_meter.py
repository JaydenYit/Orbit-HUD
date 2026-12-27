import base64, json, tempfile, time, unittest
from datetime import datetime,timezone
from pathlib import Path
from ai_meter import Meter, describe, meter, read_claude, read_codex, read_grok, stamp

class TestReaders(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.root=Path(self.temp.name); self.now=time.time()
    def tearDown(self): self.temp.cleanup()
    def test_codex_ignores_model_bucket(self):
        p=self.root/'sessions'/'2026'/'12'/'27'; p.mkdir(parents=True)
        def row(limit,used): return {'type':'event_msg','timestamp':datetime.now(timezone.utc).isoformat(),'payload':{'type':'token_count','rate_limits':{'limit_id':limit,'primary':{'used_percent':used,'window_minutes':300,'resets_at':self.now+1000}}}}
        (p/'rollout-fixture.jsonl').write_text('\n'.join(map(json.dumps,[row('codex',40),row('codex_spark',0)])),encoding='utf8')
        r=read_codex(self.root); self.assertEqual(r.meters[0].used,40); self.assertEqual(r.meters[0].label,'5 hour')
    def test_grok_only_quota_blob(self):
        def blob(key,value):
            name=base64.b32encode(key.encode()).decode().rstrip('=').lower()+'.blob'; (self.root/name).write_text(json.dumps({'schemaVersion':1,'value':value})); return name
        blob('account.weekly-usage.cache',{'percentUsed':34,'nextResetMs':(self.now+2000)*1000})
        blob('account.chat',{'percentUsed':99,'nextResetMs':(self.now+2000)*1000})
        r=read_grok(self.root); self.assertEqual(r.meters[0].used,34)
        name=blob('other.weekly-usage.cache',{'percentUsed':90,'nextResetMs':(self.now+2000)*1000})
        self.assertFalse(read_grok(self.root).meters); self.assertEqual(read_grok(self.root,name).meters[0].used,90)
    def test_claude_account_match(self):
        f=self.root/'.claude.json'; d={'oauthAccount':{'accountUuid':'a'},'cachedUsageUtilization':{'accountUuid':'a','fetchedAtMs':self.now*1000,'utilization':{'five_hour':{'utilization':20,'resets_at':datetime.fromtimestamp(self.now+1000,timezone.utc).isoformat()}}}}
        f.write_text(json.dumps(d)); self.assertEqual(read_claude(f).meters[0].used,20)
        d['oauthAccount']['accountUuid']='b'; f.write_text(json.dumps(d)); self.assertFalse(read_claude(f).meters)
    def test_expiry_and_stale(self):
        m=Meter('Weekly',34,self.now-1,self.now-100); self.assertIsNone(describe(m,self.now)[0])
        m=Meter('Weekly',34,self.now+1000,self.now-90000); self.assertIsNone(describe(m,self.now)[0])
        m=Meter('Weekly',34,self.now+1000,self.now-4000); self.assertIn('stale',describe(m,self.now)[1]); self.assertEqual(describe(m,self.now)[0],66)
    def test_invalid_input(self):
        self.assertIsNone(meter('x',float('nan'),None,self.now)); self.assertIsNone(stamp(float('inf'))); self.assertIsNone(meter('x',101,None,self.now))
    def test_missing_sources(self):
        self.assertFalse(read_codex(self.root).meters); self.assertFalse(read_grok(self.root/'missing').meters); self.assertFalse(read_claude(self.root/'missing').meters)

if __name__=='__main__': unittest.main()
