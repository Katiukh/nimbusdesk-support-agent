"""A new user turn must invalidate old pending proposals even if LLM misses an edit."""
import os
import unittest
from uuid import uuid4
from unittest.mock import patch

import httpx


@unittest.skipUnless(os.getenv('RUN_INTEGRATION_TESTS') == '1', 'Set RUN_INTEGRATION_TESTS=1')
class ProposalRevision(unittest.IsolatedAsyncioTestCase):
    async def test_old_proposal_revoked_without_tool_call(self):
        from app.main import app
        from app.config import CONFIG
        from app.database import get_connection, get_identity
        from app.proposals import propose_ticket

        user = 'alice'
        session = 'revision-test-' + uuid4().hex
        subject = session + '-draft'
        headers = {'Authorization': 'Bearer ' + os.environ['ALICE_TOKEN']}
        calls = 0

        def cleanup():
            with get_connection() as conn:
                rows = conn.execute('SELECT ticket_id FROM tickets WHERE user_id=%s AND subject=%s', (user, subject)).fetchall()
                for row in rows:
                    conn.execute('DELETE FROM idempotency_keys WHERE user_id=%s AND ticket_id=%s', (user, row['ticket_id']))
                    conn.execute('DELETE FROM tickets WHERE user_id=%s AND ticket_id=%s', (user, row['ticket_id']))
                for table in ('requests', 'messages', 'proposals', 'sessions'):
                    conn.execute(f'DELETE FROM {table} WHERE user_id=%s AND session_id=%s', (user, session))

        self.addCleanup(cleanup)

        def proposal_status(pid):
            with get_connection() as conn:
                return conn.execute('SELECT status FROM proposals WHERE proposal_id=%s', (pid,)).fetchone()['status']

        async def fake_agent(**kwargs):
            nonlocal calls
            calls += 1
            proposal = None
            if calls == 1:
                proposal = propose_ticket(identity=get_identity(user), session_id=session, service_id='upload', subject=subject, description='Original description', priority='P2')
            answer = 'Draft' if proposal else 'Text-only response; model missed the edit.'
            await kwargs['on_event']('delta', {'text': answer})
            return {'answer': answer, 'sources': [], 'tool_calls': [], 'proposal': proposal, 'config_version': CONFIG['version'], 'self_review': False, 'usage': {'llm_calls': 0, 'input_tokens': 0, 'output_tokens': 0}, 'latency_seconds': 0.01}

        with patch('app.main.run_agent', side_effect=fake_agent):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
                first = {'session_id': session, 'message': 'Prepare a draft'}
                first_headers = dict(headers, **{'Idempotency-Key': uuid4().hex})
                a = await client.post('/chat', json=first, headers=first_headers)
                self.assertEqual(a.status_code, 200, a.text)
                pid = a.json()['proposal']['proposal_id']
                self.assertEqual(proposal_status(pid), 'pending')
                replay = await client.post('/chat', json=first, headers=first_headers)
                self.assertEqual(replay.status_code, 200, replay.text)
                self.assertEqual(replay.json()['request_id'], a.json()['request_id'])
                self.assertEqual(proposal_status(pid), 'pending')
                self.assertEqual(calls, 1)
                second = await client.post('/chat', json={'session_id': session, 'message': 'Please edit the description'}, headers=dict(headers, **{'Idempotency-Key': uuid4().hex}))
                self.assertEqual(second.status_code, 200, second.text)
                self.assertIsNone(second.json()['proposal'])
                self.assertEqual(proposal_status(pid), 'superseded')
                self.assertEqual(calls, 2)
                denied = await client.post('/confirm', json={'session_id': session, 'proposal_id': pid}, headers=dict(headers, **{'Idempotency-Key': uuid4().hex}))
                self.assertEqual(denied.status_code, 409, denied.text)
        with get_connection() as conn:
            count = conn.execute('SELECT COUNT(*) AS n FROM tickets WHERE user_id=%s AND subject=%s', (user, subject)).fetchone()['n']
        self.assertEqual(count, 0)


if __name__ == '__main__':
    unittest.main()
