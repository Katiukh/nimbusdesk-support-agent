import asyncio
import hashlib
import json
import logging
import time

from contextlib import suppress
from uuid import uuid4

from anyio import CancelScope
from fastapi import FastAPI, Depends, HTTPException, Header
from fastapi.responses import StreamingResponse, Response
from prometheus_client import generate_latest, CONTENT_TYPE_LATEST
from opentelemetry import trace
from app.telemetry import init_tracing, span, current_trace_id, REQUESTS, DURATION, TTFT
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, ConfigDict, Field
from psycopg.types.json import Jsonb

from app.config import CONFIG
from app.auth import authenticate, security
from app.database import get_connection
from app.history import ensure_session, load_history, save_turn
from app.agent import AgentLimitError, run_agent
from app.reliability import LLMBudgetExceeded
from app.proposals import confirm_proposal
from app.memory import remember_fact, update_memory, delete_memory


app = FastAPI(title="NimbusDesk Agent API")
logger = logging.getLogger(__name__)
chat_slots = asyncio.Semaphore(CONFIG["limits"]["max_concurrency"])


@app.on_event("startup")
def startup_tracing():
    init_tracing()


@app.get("/metrics")
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1, max_length=128)
    message: str = Field(min_length=1, max_length=8000)


class ConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(min_length=1, max_length=128)
    proposal_id: str = Field(min_length=1, max_length=128)


class RememberRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    memory_key: str = Field(min_length=1, max_length=128)
    value: str = Field(min_length=1, max_length=2000)


class UpdateMemoryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: str = Field(min_length=1, max_length=2000)


def calculate_payload_hash(body):
    payload = json.dumps(
        body.model_dump(),
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def finish_request(conn, request_id, status, error=None):
    conn.execute(
        """
        UPDATE requests
        SET status = %s,
            error = %s,
            finished_at = NOW()
        WHERE request_id = %s
        """,
        (status, error, request_id),
    )
    conn.commit()


@app.get("/health")
def health():
    with get_connection() as conn:
        conn.execute("SELECT 1")
    return {"status": "ok"}


async def execute_chat(
    body,
    identity,
    credentials,
    idempotency_key,
    on_event=None,
):
    started = time.perf_counter()
    version = CONFIG["version"]
    status = "failed"
    replayed = False

    async def forward_event(event, data):
        nonlocal replayed
        if event == "start" and data.get("replayed"):
            replayed = True
        if on_event is not None:
            await on_event(event, data)

    with span("chat.request", **{"config.version": version}) as root:
        try:
            if chat_slots.locked():
                raise HTTPException(429, "Concurrent chat limit exceeded")
            async with chat_slots:
                result = await _execute_chat(
                    body, identity, credentials, idempotency_key, forward_event,
                )
            status = "replayed" if replayed else "completed"
            root.set_attribute("request.id", result["request_id"])
            return result
        except asyncio.CancelledError:
            status = "cancelled"
            raise
        except HTTPException as exc:
            status = {422: "limit", 429: "overload", 409: "conflict", 504: "timeout"}.get(exc.status_code, "failed")
            root.set_attribute("http.status_code", exc.status_code)
            raise
        finally:
            root.set_attribute("request.status", status)
            REQUESTS.labels(status, version).inc()
            DURATION.labels(status, version).observe(time.perf_counter() - started)

async def _execute_chat(
    body,
    identity,
    credentials,
    idempotency_key,
    on_event=None,
):
    started_at = time.perf_counter()
    ttft = None
    request_span = trace.get_current_span()

    async def emit(event, data):
        nonlocal ttft

        if (
            event == "delta"
            and data.get("text", "").strip()
            and ttft is None
        ):
            ttft = time.perf_counter() - started_at
            request_span.add_event("answer.first_text", {"ttft_seconds": ttft})
            request_span.set_attribute("request.ttft_seconds", ttft)

        if on_event is not None:
            await on_event(event, data)

    user_id = identity["user_id"]
    session_id = body.session_id
    token = credentials.credentials

    request_id = str(uuid4())
    payload_hash = calculate_payload_hash(body)
    lock_key = json.dumps([user_id, session_id])

    with get_connection() as conn:
        # Session-level advisory lock is held until connection close.
        lock = conn.execute(
            """
            SELECT pg_try_advisory_lock(
                hashtextextended(%s, 0)
            ) AS acquired
            """,
            (lock_key,),
        ).fetchone()

        if not lock["acquired"]:
            raise HTTPException(
                409, "Another request is running in this session",
            )

        ensure_session(conn, user_id, session_id)

        # Register request
        inserted = conn.execute(
            """
            INSERT INTO requests (
                request_id,
                user_id,
                session_id,
                status,
                idempotency_key,
                payload_hash,
                config_version
            )
            VALUES (
                %s, %s, %s, 'running',
                %s, %s, %s
            )
            ON CONFLICT (user_id, idempotency_key)
            DO NOTHING
            RETURNING request_id
            """,
            (
                request_id,
                user_id,
                session_id,
                idempotency_key,
                payload_hash,
                CONFIG["version"],
            ),
        ).fetchone()

        # Handle repeated request
        if inserted is None:
            previous = conn.execute(
                """
                SELECT request_id, status, payload_hash, result
                FROM requests
                WHERE user_id = %s
                    AND idempotency_key = %s
                """,
                (user_id, idempotency_key),
            ).fetchone()

            if previous["payload_hash"] != payload_hash:
                raise HTTPException(409, "Idempotency key conflict")

            if previous["status"] == "completed":
                result = previous["result"]
                trace.get_current_span().set_attribute("request.replayed", True)
                await emit("start", {
                    "request_id": previous["request_id"],
                    "replayed": True,
                })
                await emit("delta", {"text": result["answer"]})
                return result

            raise HTTPException(
                409, f"Previous request status: {previous['status']}",
            )

        # A newly accepted turn invalidates old, unconfirmed consent targets.
        # Do this under the session advisory lock, even if inference fails.
        # Idempotent replays returned above do not change proposal state.
        conn.execute(
            """
            UPDATE proposals
            SET status = 'superseded'
            WHERE user_id = %s AND session_id = %s
                AND status = 'pending'
            """,
            (user_id, session_id),
        )

        # Commit before inference; the session-level lock remains active.
        conn.commit()

        try:
            trace.get_current_span().set_attribute("request.id", request_id)
            await emit("start", {"request_id": request_id, "trace_id": current_trace_id()})

            with span("history.load") as history_span:
                history = await asyncio.to_thread(load_history, user_id, session_id)
                history_span.set_attribute("history.messages", len(history))

            result = await asyncio.wait_for(
                run_agent(
                    message=body.message,
                    identity=identity,
                    session_id=session_id,
                    token=token,
                    history=history,
                    config=CONFIG,
                    on_event=emit,
                ),
                timeout=CONFIG["limits"]["request_timeout_seconds"],
            )

            result["request_id"] = request_id
            result["ttft_seconds"] = ttft
            result["trace_id"] = current_trace_id()
            if ttft is not None:
                trace.get_current_span().set_attribute("request.ttft_seconds", ttft)
                TTFT.labels(CONFIG["version"]).observe(ttft)
            for k, v in result["usage"].items():
                trace.get_current_span().set_attribute("usage." + k, v)

            # Persist the completed turn and request in one transaction.
            with span("history.persist"):
                save_turn(
                    conn, user_id, session_id, body.message, result["answer"],
                )
    
                conn.execute(
                    """
                    UPDATE requests
                    SET status = 'completed',
                        result = %s,
                        finished_at = NOW()
                    WHERE request_id = %s
                    """,
                    (Jsonb(result), request_id),
                )
                conn.commit()

            return result

        except asyncio.CancelledError:
            conn.rollback()
            finish_request(conn, request_id, "cancelled")
            raise

        except TimeoutError:
            conn.rollback()
            finish_request(conn, request_id, "failed", "request_timeout")
            raise HTTPException(504, "Request timeout")

        except (AgentLimitError, LLMBudgetExceeded) as exc:
            conn.rollback()
            finish_request(conn, request_id, "failed", type(exc).__name__)
            raise HTTPException(422, str(exc)) from exc

        except Exception as exc:
            conn.rollback()
            finish_request(conn, request_id, "failed", type(exc).__name__)
            # Avoid logging user messages or raw tool responses.
            logger.warning("Agent request %s failed: %s", request_id, type(exc).__name__)
            raise HTTPException(502, "Agent execution failed") from exc


@app.post("/chat")
async def chat(
    body: ChatRequest,
    identity: dict = Depends(authenticate),
    credentials: HTTPAuthorizationCredentials = Depends(security),
    idempotency_key: str = Header(
        alias="Idempotency-Key",
        min_length=1,
        max_length=128,
    ),
):
    return await execute_chat(body, identity, credentials, idempotency_key)


@app.post("/chat/stream")
async def chat_stream(
    body: ChatRequest,
    identity: dict = Depends(authenticate),
    credentials: HTTPAuthorizationCredentials = Depends(security),
    idempotency_key: str = Header(
        alias="Idempotency-Key",
        min_length=1,
        max_length=128,
    ),
):
    async def generate():
        queue = asyncio.Queue()

        async def on_event(event, data):
            await queue.put((event, data))

        async def producer():
            try:
                result = await execute_chat(
                    body,
                    identity,
                    credentials,
                    idempotency_key,
                    on_event=on_event,
                )
                await queue.put(("done", result))

            except HTTPException as exc:
                await queue.put(("error", {
                    "status_code": exc.status_code,
                    "detail": exc.detail,
                }))

            except Exception:
                await queue.put(("error", {
                    "detail": "Internal execution error",
                }))

            finally:
                queue.put_nowait(None)

        task = asyncio.create_task(producer())

        try:
            while True:
                item = await queue.get()

                if item is None:
                    break

                event, data = item
                yield (
                    f"event: {event}\n"
                    f"data: {json.dumps(data, ensure_ascii=False)}\n\n"
                )

        finally:
            if not task.done():
                task.cancel()

            # Complete cancellation cleanup even if the HTTP stream was cancelled.
            with CancelScope(shield=True):
                with suppress(asyncio.CancelledError):
                    await task

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@app.post("/confirm")
async def confirm(
    body: ConfirmRequest,
    identity: dict = Depends(authenticate),
    credentials: HTTPAuthorizationCredentials = Depends(security),
    idempotency_key: str = Header(
        alias="Idempotency-Key",
        min_length=1,
        max_length=128,
    ),
):
    with span("action.confirm") as confirmation_span:
        with span("tool.create_ticket"):
            ticket = await confirm_proposal(
                identity=identity,
                session_id=body.session_id,
                proposal_id=body.proposal_id,
                idempotency_key=idempotency_key,
                token=credentials.credentials,
            )
        confirmation_span.set_attribute("action.status", "created")
    return {"status": "created", "ticket": ticket}


@app.post("/memory")
def remember(
    body: RememberRequest,
    identity: dict = Depends(authenticate),
):
    result = remember_fact(
        identity["user_id"], body.memory_key, body.value,
    )
    return {"status": "saved", **result}


@app.patch("/memory/{memory_key}")
def update(
    memory_key: str,
    body: UpdateMemoryRequest,
    identity: dict = Depends(authenticate),
):
    try:
        result = update_memory(identity["user_id"], memory_key, body.value)
    except ValueError:
        raise HTTPException(404, "Memory fact not found")
    return {"status": "updated", **result}


@app.delete("/memory/{memory_key}")
def forget(
    memory_key: str,
    identity: dict = Depends(authenticate),
):
    deleted = delete_memory(identity["user_id"], memory_key)
    if not deleted:
        raise HTTPException(404, "Memory fact not found")
    return {"status": "deleted", "memory_key": memory_key}
