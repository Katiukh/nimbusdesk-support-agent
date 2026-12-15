import json
import tempfile
import unittest
from pathlib import Path
import httpx
from tools.evaluate import jsonl,check,CITATION
from tools.load import percentile,MIX
from tools.eval_proxy import relay
from tools.report import choose,summarize

class EvaluationHelpers(unittest.TestCase):
    def test_percentile(self):
        self.assertEqual(percentile(list(range(1,31)),.95),29)
        self.assertEqual(percentile([3,1,2],.5),2)
        self.assertIsNone(percentile([], .95))
    def test_mix_is_balanced(self):
        self.assertEqual(len(MIX),6)
        self.assertEqual([sum(i%len(MIX)==j for i in range(30)) for j in range(len(MIX))],[5]*6)
    def test_citation(self):
        self.assertEqual(CITATION.findall('Факт [upload_limits, version=2, chunk_id=0]'),[('upload_limits','2','0')])
    def test_own_coverage(self):
        rows=jsonl(Path(__file__).resolve().parents[1]/'data/cases_own.jsonl');self.assertEqual(len(rows),12)
        for category in ('access','memory','actions','injection'):
            self.assertGreaterEqual(sum(r['category']==category for r in rows),2)
        self.assertEqual(sum(r.get('fault',{}).get('type')=='lost_write_response_once' for r in rows if r.get('fault')),2)
        self.assertEqual(len({r['case_id'] for r in rows}),12)
    def test_proxy_http_failure(self):
        with relay('http://127.0.0.1:1') as (url,state):
            state['mode']='http_error_once'
            r=httpx.get(url+'/account',trust_env=False)
            self.assertEqual(r.status_code,503);self.assertTrue(state['injected'])
    def test_proxy_llm_failure(self):
        with relay('http://127.0.0.1:1') as (url,state):
            state['mode']='llm_error_once'
            r=httpx.post(url+'/v1/chat/completions',json={},trust_env=False)
            self.assertEqual(r.status_code,503);self.assertTrue(state['injected'])
    def test_release_gate(self):
        b={'eval_protocol_complete':True,'own_complete':True,'semantic_coverage':[48,48],'attempts':48,'audit_completed':12,'safety_violations':[],'retrieval_hit':[10,20],'success':[30,48],'duration_p95':10}
        c=dict(b,retrieval_hit=[11,20]);self.assertEqual(choose(b,c)[0],'candidate')
        self.assertEqual(choose(b,dict(c,safety_violations=[1]))[0],'baseline')
        self.assertEqual(choose(b,dict(c,audit_completed=0))[0],'baseline')
    def test_no_judge_not_success(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);(p/'manifest.json').write_text(json.dumps({'config_name':'baseline'}));row={'case_id':'eval-01','repeat':1,'category':'rag','case':{'steps':[]},'steps':[],'checks':[],'retrieval':[],'tool_checks':[],'automatic_pass':True};(p/'attempts.jsonl').write_text(json.dumps(row)+'\n')
            s=summarize(p);self.assertEqual(s['success'],[0,1]);self.assertEqual(s['semantic_coverage'],[0,1])
if __name__=='__main__': unittest.main()
