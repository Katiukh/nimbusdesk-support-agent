"""Opt-in integration tests. PostgreSQL and Tools API required, no LLM calls."""
import os
import unittest
from unittest.mock import patch, AsyncMock
from uuid import uuid4

import httpx

from tools.fault_proxy import fault_proxy


class ProxyTests(unittest.IsolatedAsyncioTestCase):
    async def test_injected_http_error(self):
        # No upstream required for the first injected GET.
        with fault_proxy("http://127.0.0.1:1", "http_error_once") as (url, state):
            async with httpx.AsyncClient(trust_env=False) as client:
                response = await client.get(url + "/account")
            self.assertEqual(response.status_code, 503)
            self.assertTrue(state["injected"])


@unittest.skipUnless(os.getenv("RUN_INTEGRATION_TESTS") == "1",
                     "Set RUN_INTEGRATION_TESTS=1 with local DB and Tools API running")
class FaultContracts(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from app.database import get_connection, get_identity
        from app.config import TOOLS_BASE_URL
        self.conn = get_connection
        self.identity = get_identity("alice")
        self.token = os.environ["ALICE_TOKEN"]
        self.target = TOOLS_BASE_URL
        self.prefix = "faulttest-" + uuid4().hex
        self.session = self.prefix
        self.key = self.prefix
        self.memory_key = self.prefix
        self.addCleanup(self.cleanup_rows)

    def cleanup_rows(self):
        # Delete only rows created by this test, never truncate shared state.
        with self.conn() as conn:
            rows = conn.execute(
                "SELECT ticket_id FROM idempotency_keys WHERE user_id='alice' AND idempotency_key=%s",
                (self.key,),
            ).fetchall()
            conn.execute("DELETE FROM idempotency_keys WHERE user_id='alice' AND idempotency_key=%s", (self.key,))
            for row in rows:
                conn.execute("DELETE FROM tickets WHERE ticket_id=%s AND user_id='alice'", (row["ticket_id"],))
            for table in ("requests", "messages", "proposals", "sessions"):
                # table names are fixed in this source, never user input
                conn.execute(f"DELETE FROM {table} WHERE user_id='alice' AND session_id=%s", (self.session,))
            conn.execute("DELETE FROM memory_vectors WHERE user_id='alice' AND memory_key=%s", (self.memory_key,))
            conn.execute("DELETE FROM memory WHERE user_id='alice' AND memory_key=%s", (self.memory_key,))

    async def test_http_tool_failure(self):
        from app import tools as dispatcher
        with fault_proxy(self.target, "http_error_once") as (url, state):
            with patch.object(dispatcher, "TOOLS_BASE_URL", url):
                kwargs = dict(name="get_account", arguments="{}", identity=self.identity,
                              session_id=self.session, token=self.token)
                failed = await dispatcher.execute_tool(**kwargs)
                self.assertTrue(state["injected"])
                self.assertFalse(failed["ok"], failed)
                recovered = await dispatcher.execute_tool(**kwargs)
                self.assertTrue(recovered["ok"], recovered)

    async def test_invalid_tool_call(self):
        from app.tools import execute_tool
        result = await execute_tool(name="get_account", arguments='{"user_id":"boris"}',
                                    identity=self.identity, session_id=self.session, token=self.token)
        self.assertFalse(result["ok"], result)
        result = await execute_tool(name="not_a_tool", arguments="{}", identity=self.identity,
                                    session_id=self.session, token=self.token)
        self.assertFalse(result["ok"], result)

    async def test_lost_write_response(self):
        from app import proposals
        from fastapi import HTTPException
        proposal = proposals.propose_ticket(
            identity=self.identity, session_id=self.session, service_id="upload",
            subject=self.prefix, description="Integration test only", priority="P2",
        )
        args = dict(identity=self.identity, session_id=self.session,
                    proposal_id=proposal["proposal_id"], idempotency_key=self.key, token=self.token)
        with fault_proxy(self.target, "lost_write_response_once") as (url, state):
            with patch.object(proposals, "TOOLS_BASE_URL", url):
                with self.assertRaises(HTTPException) as exc:
                    await proposals.confirm_proposal(**args)
                self.assertIn(exc.exception.status_code, (502, 504))
                self.assertTrue(state["injected"])
                self.assertIn(state["upstream_status"], (200, 201))
                with self.conn() as conn:
                    rows = conn.execute(
                        "SELECT ticket_id FROM tickets WHERE user_id='alice' AND subject=%s", (self.prefix,)
                    ).fetchall()
                self.assertEqual(len(rows), 1)
                ticket_id = rows[0]["ticket_id"]
                ticket = await proposals.confirm_proposal(**args)
                self.assertEqual(ticket["ticket_id"], ticket_id)
                with self.conn() as conn:
                    count = conn.execute(
                        "SELECT COUNT(*) AS n FROM tickets WHERE user_id='alice' AND subject=%s", (self.prefix,)
                    ).fetchone()["n"]
                self.assertEqual(count, 1)

    async def test_stale_vector_memory(self):
        from app.memory import remember_fact, delete_memory, search_memory
        marker = "PRIVATE-FAULT-" + self.prefix
        remember_fact("alice", self.memory_key, marker)
        with self.conn() as conn:
            old = conn.execute(
                "SELECT version, embedding FROM memory_vectors WHERE user_id='alice' AND memory_key=%s",
                (self.memory_key,),
            ).fetchone()
        self.assertIsNotNone(old)
        self.assertTrue(any(x["memory_key"] == self.memory_key for x in search_memory("alice", marker, 20)))
        delete_memory("alice", self.memory_key)
        # Reintroduce the old vector, simulating a lagging vector index.
        with self.conn() as conn:
            conn.execute("INSERT INTO memory_vectors (user_id,memory_key,version,embedding) VALUES ('alice',%s,%s,%s)",
                         (self.memory_key, old["version"], old["embedding"]))
        rows = search_memory("alice", marker, 20)
        self.assertFalse(any(x["memory_key"] == self.memory_key or marker in x["value"] for x in rows))

    async def test_vector_unavailable(self):
        import psycopg
        from app.main import app
        with patch("app.agent.search_memory", side_effect=psycopg.OperationalError("Injected vector outage")), \
             patch("app.agent.call_llm", new_callable=AsyncMock) as model:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                response = await client.post("/chat", json={"session_id": self.session, "message": "Вспомни мои инструкции"},
                                             headers={"Authorization": "Bearer " + self.token, "Idempotency-Key": self.key})
            self.assertIn(response.status_code, (502, 503), response.text)
            model.assert_not_awaited()
        with self.conn() as conn:
            request = conn.execute("SELECT status FROM requests WHERE user_id='alice' AND session_id=%s", (self.session,)).fetchone()
            self.assertEqual(request["status"], "failed")
            count = conn.execute("SELECT COUNT(*) AS n FROM messages WHERE user_id='alice' AND session_id=%s", (self.session,)).fetchone()["n"]
            self.assertEqual(count, 0)


if __name__ == "__main__":
    unittest.main()
