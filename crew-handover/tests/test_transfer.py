import json,sys,unittest,sqlite3,hashlib,tempfile,os
from pathlib import Path
from unittest.mock import patch
root=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(root/'crew-publish/scripts'),str(root/'crew-handover/scripts')]
os.environ.setdefault('CREW_PROFILE',str(root/'profile.example'))
import publish as p, history as h, audit, review
p.table_kind=lambda:'feishu'
class Cases(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory();self.addCleanup(d.cleanup)
        self.d=Path(d.name);self.db=self.d/'test.sqlite3';lib=self.d/'.clipmind';lib.mkdir()
        b=b'synthetic';self.sig=hashlib.sha256(b).hexdigest()
        (self.d/'v').write_bytes(b)
        (lib/'index.json').write_text(json.dumps(dict(sources={'v':dict(size=len(b))},shots={'s':dict(source='v',source_sha256='1234567890',start=1,end=3)})))
        (lib/'ledger.json').write_text('{"uses":[]}')
        db=sqlite3.connect(self.db)
        db.execute('create table uses(job_key,item_id,shot_id,content_sha256,source_start,source_end,status)')
        for a,b,s in [(0,1,'committed'),(1,2,'reserved'),(2,4,'committed'),(1,3,'released'),(1,3,'committed')]:
            db.execute('insert into uses values(1,1,1,?,?,?,?)',(self.sig,a,b,s))
        db.commit();db.close()
    def setup_share(self):
        self.lib=self.d/'素材库'; self.lib.mkdir()
        for n in ('.clipmind','v'):(self.d/n).rename(self.lib/n)
        self.b=self.d/'历史用量/demo'
        self.b.mkdir(parents=True)
        self.db.rename(self.b/'material_usage.sqlite3')
        self.db=self.b/'material_usage.sqlite3'
        self.sign()
    def sign(self):
        sig=hashlib.sha256(self.db.read_bytes()).hexdigest()
        (self.b/'verification.json').write_text(json.dumps(dict(file_sha256=sig)))
        (self.d/'profile').mkdir(exist_ok=True);(self.d/'profile/config.json').write_text(json.dumps(dict(library='素材库',usage_history_dir='历史用量')))
        self.env=dict(CREW_PROFILE=str(self.d/'profile'))
    def advise(self):
        with patch.dict(os.environ,self.env):return h.advise(self.lib,['s'])
    def drop_one(self):
        with sqlite3.connect(self.db) as c:c.execute("delete from uses where source_start=2")
        self.sign()
    def test_over_cap_only_warns(self):
        self.setup_share();self.assertIn('建议换一个镜头',self.advise()[0])
    def test_under_cap_is_quiet(self):
        self.setup_share();self.drop_one();self.assertEqual(self.advise(),[])
    def test_newest_baseline_found_without_setting(self):
        self.setup_share();self.assertIn('demo',self.advise()[-1])
    def test_not_configured_is_silent(self):
        self.setup_share();(self.d/'profile/config.json').write_text('{}');self.assertEqual(self.advise(),[])
    def test_bad_digest_or_no_file(self):
        self.setup_share()
        with self.db.open('ab') as f:f.write(b'X')
        self.assertIn('没找到',self.advise()[0])
    def test_alias_counts_as_same_footage(self):
        self.setup_share();self.drop_one()
        d=self.lib/'.clipmind'
        data=json.loads((d/'index.json').read_text())
        data['sources']['w']=dict(size=9);(self.lib/'w').write_bytes(b'synthetic')
        data['shots']['alias']=dict(data['shots']['s'],source='w')
        (d/'index.json').write_text(json.dumps(data))
        (d/'ledger.json').write_text('{"uses":[{"shot":"alias"}]}')
        self.assertIn('新增 1',self.advise()[0])
    def test_no_denominator(self):
        x=review.metrics(impressions=0,clicks=0,revenue="1",cost="0")
        self.assertIsNone(x["product_ctr_fraction"]);self.assertIsNone(x["gross_revenue_per_cost"])
    def test_real_zero(self):
        self.assertEqual(review.metrics(20,0)["product_ctr_fraction"],"0.000000")
    def test_copy(self):
        dest=self.d/'new.sqlite3'
        self.assertEqual(h.snapshot(self.db,dest)['rows'],4)
        self.assertEqual(h.load(dest),h.load(self.db))
        self.assertRaises(ValueError,h.snapshot,self.db,dest)
    def test_overlap(self):
        row=h.check(self.d,['s'],h.load(self.db),3)['候选'][0]
        self.assertEqual((row['committed'],row['reserved'],row['historical_limit_reached']),(2,1,True))
        self.assertFalse(h.check(self.d,['s'],h.load(self.db),6)['候选'][0]['historical_limit_reached'])
    def test_duplicate_shot(self):
        self.assertRaises(ValueError,h.check,self.d,['s','s'],h.load(self.db),6)
    def test_short_hash(self):
        v=audit.audit(self.d,self.db);self.assertIsNone(v['索引未匹配原片指纹数']);self.assertTrue(v['待核'])
    def test_identity(self):
        with patch.object(p,'local',return_value={'user_binding':'old'}),patch.object(p,'identity',return_value=('new','x')):
            self.assertRaises(p.Stop,p.check_user)
    def test_unbound(self):
        with patch.object(p,'identity') as i:self.assertRaises(p.Stop,p.check_user);i.assert_not_called()
    def pages(self,*pages):
        """假的 lark：每次调用交出一页。"""
        it=iter(pages)
        def lark(*a,cwd=None,timeout=0):
            rows=next(it);name=a[a.index('--output')+1]
            (Path(cwd)/name).write_text('\n'.join(json.dumps(dict(record_id=i)) for i in rows))
            return type('R',(),dict(returncode=0,stdout='',stderr=''))()
        return patch.object(p,'lark',side_effect=lark)
    def test_paginate(self):
        a=[str(i) for i in range(2000)]
        with self.pages(a,['x']):self.assertEqual(len(p.load_rows(['产品'])),2001)
    def test_table_moved_rereads(self):
        a=[str(i) for i in range(2000)]
        with self.pages(a,['0'],a,['x']),patch.object(p.time,'sleep'):self.assertEqual(len(p.load_rows(['产品'])),2001)
    def test_table_keeps_moving(self):
        a=[str(i) for i in range(2000)]
        with self.pages(*[a,['0']]*4),patch.object(p.time,'sleep'):self.assertRaises(p.Stop,p.load_rows,['产品'])
    def test_read_failure(self):
        r=type('R',(),dict(returncode=1,stdout='',stderr='no scope'))()
        with patch.object(p,'lark',return_value=r):self.assertRaisesRegex(p.Stop,'no scope',p.load_rows,['产品'])
    def cli(self,*argv):
        with patch.object(sys.stdin,'isatty',return_value=False),patch.object(sys,'argv',['x.py',*argv]),patch.object(p,'HOME',self.d/'home'),patch.object(p,'check_user'):
            return p.cli(lambda:7)
    def test_only_risky_steps_need_a_terminal(self):
        for c in ('submit','unlock','requeue'):self.assertEqual(self.cli(c,'x'),2)
        for c in (['register','v','--write'],['release','1'],['ads-done','1','--write'],['verify','--write'],['mark','r','u']):self.assertEqual(self.cli(*c),7)
if __name__=='__main__':unittest.main()
