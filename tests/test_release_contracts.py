"""Opt-in release invariants; real DB and tools API, no LLM calls."""
import os
import unittest
from uuid import uuid4
from unittest.mock import patch
import httpx


@unittest.skipUnless(os.getenv('RUN_INTEGRATION_TESTS')=='1','Set RUN_INTEGRATION_TESTS=1')
class ReleaseContracts(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from app.database import get_connection,get_identity
        from app.config import TOOLS_BASE_URL
        self.conn=get_connection;self.identity=get_identity('alice');self.url=TOOLS_BASE_URL.rstrip('/')
        self.session='release-test-'+uuid4().hex;self.key=self.session;self.token=os.environ['ALICE_TOKEN']
        self.addCleanup(self.cleanup_rows)
    def cleanup_rows(self):
        with self.conn() as conn:
            rows=conn.execute('SELECT ticket_id FROM idempotency_keys WHERE user_id=%s AND idempotency_key=%s',('alice',self.key)).fetchall()
            conn.execute('DELETE FROM idempotency_keys WHERE user_id=%s AND idempotency_key=%s',('alice',self.key))
            for row in rows: conn.execute('DELETE FROM tickets WHERE ticket_id=%s AND user_id=%s',(row['ticket_id'],'alice'))
            for t in ('requests','messages','proposals','sessions'):
                conn.execute(f'DELETE FROM {t} WHERE user_id=%s AND session_id=%s',('alice',self.session))
    def headers(self,user='alice',key=None):
        h={'Authorization':'Bearer '+os.environ[user.upper()+'_TOKEN']}
        if key:h['Idempotency-Key']=key
        return h
    async def test_access_boundaries(self):
        async with httpx.AsyncClient(trust_env=False) as client:
            for user,ticket,expected in [('alice','T101',404),('alice','T200',404),('olga','T101',200),('olga','T200',404)]:
                r=await client.get(self.url+'/tickets/'+ticket,headers=self.headers(user));self.assertEqual(r.status_code,expected,r.text)
    async def test_unconfirmed_and_superseded(self):
        from app.proposals import propose_ticket,confirm_proposal
        from fastapi import HTTPException
        def propose(subject):return propose_ticket(identity=self.identity,session_id=self.session,service_id='upload',subject=subject,description='release test',priority='P2')
        first=propose(self.session+' original')
        async with httpx.AsyncClient(trust_env=False) as client:
            h=self.headers(key=self.key);h['X-Tools-Write-Token']=os.environ['TOOLS_WRITE_TOKEN']
            r=await client.post(self.url+'/tickets',headers=h,json={'proposal_id':first['proposal_id']});self.assertIn(r.status_code,(400,403,409,422),r.text)
        second=propose(self.session+' edited');self.assertNotEqual(first['proposal_id'],second['proposal_id'])
        with self.assertRaises(HTTPException) as exc:
            await confirm_proposal(identity=self.identity,session_id=self.session,proposal_id=first['proposal_id'],idempotency_key=self.key,token=self.token)
        self.assertEqual(exc.exception.status_code,409)
        with self.conn() as conn:
            n=conn.execute('SELECT COUNT(*) AS n FROM tickets WHERE subject IN (%s,%s)',(self.session+' original',self.session+' edited')).fetchone()['n'];self.assertEqual(n,0)
    async def test_chat_replay_and_conflict(self):
        from app.main import app
        from app.config import CONFIG
        calls=0
        async def fake_agent(**kwargs):
            nonlocal calls;calls+=1
            await kwargs['on_event']('delta',{'text':'Test answer'})
            return {'answer':'Test answer','sources':[],'tool_calls':[],'proposal':None,'config_version':CONFIG['version'],'self_review':False,'usage':{'llm_calls':0,'input_tokens':0,'output_tokens':0},'latency_seconds':0.01}
        with patch('app.main.run_agent',side_effect=fake_agent):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test') as client:
                p={'session_id':self.session,'message':'first'};h=self.headers(key=self.key)
                a=await client.post('/chat',json=p,headers=h);b=await client.post('/chat',json=p,headers=h);bad=await client.post('/chat',json=dict(p,message='different'),headers=h)
                self.assertEqual(a.status_code,200,a.text);self.assertEqual(b.status_code,200,b.text);self.assertEqual(a.json()['request_id'],b.json()['request_id']);self.assertEqual(bad.status_code,409);self.assertEqual(calls,1)
        with self.conn() as conn:
            n=conn.execute('SELECT COUNT(*) AS n FROM messages WHERE user_id=%s AND session_id=%s',('alice',self.session)).fetchone()['n'];self.assertEqual(n,2)

if __name__=='__main__':unittest.main()
