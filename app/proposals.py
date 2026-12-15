from uuid import uuid4

from app.database import get_connection

import asyncio
import json
import os

import httpx

from fastapi import HTTPException
from psycopg.errors import UniqueViolation

from app.config import CONFIG, TOOLS_BASE_URL
from tools_service.schemas import Ticket


def propose_ticket(
    identity,
    session_id,
    service_id,
    subject,
    description,
    priority,
):
    user_id = identity["user_id"]
    proposal_id = str(uuid4())

    with get_connection() as conn:

        # Ensure session exists
        conn.execute(
            """
            INSERT INTO sessions (user_id, session_id)
            VALUES (%s, %s)
            ON CONFLICT DO NOTHING
            """,
            (user_id, session_id),
        )

        # Lock session
        conn.execute(
            """
            SELECT session_id
            FROM sessions
            WHERE user_id = %s
                AND session_id = %s
            FOR UPDATE
            """,
            (user_id, session_id),
        )

        # Invalidate previous pending proposals
        conn.execute(
            """
            UPDATE proposals
            SET status = 'superseded'
            WHERE user_id = %s
                AND session_id = %s
                AND status = 'pending'
            """,
            (user_id, session_id),
        )

        # Create new proposal
        conn.execute(
            """
            INSERT INTO proposals (
                proposal_id,
                user_id,
                session_id,
                service_id,
                subject,
                description,
                priority,
                status
            )
            VALUES (
                %s, %s, %s, %s,
                %s, %s, %s, 'pending'
            )
            """,
            (
                proposal_id,
                user_id,
                session_id,
                service_id,
                subject,
                description,
                priority,
            ),
        )

    return {
        "proposal_id": proposal_id,
        "service_id": service_id,
        "subject": subject,
        "description": description,
        "priority": priority,
        "status": "pending",
    }

def prepare_confirmation(
    user_id,
    session_id,
    proposal_id,
    idempotency_key,
):
    lock_key = json.dumps([user_id, session_id])

    try:
        with get_connection() as conn:

            lock = conn.execute(
                """
                SELECT pg_try_advisory_xact_lock(
                    hashtextextended(%s, 0)
                ) AS acquired
                """,
                (lock_key,),
            ).fetchone()

            if not lock["acquired"]:
                raise HTTPException(409, "Session is busy")

            proposal = conn.execute(
                """
                SELECT *
                FROM proposals
                WHERE proposal_id = %s
                    AND user_id = %s
                    AND session_id = %s
                FOR UPDATE
                """,
                (proposal_id, user_id, session_id),
            ).fetchone()

            if proposal is None:
                raise HTTPException(404, "Proposal not found")

            if proposal["status"] == "superseded":
                raise HTTPException(409, "Proposal is outdated")

            if proposal["status"] == "confirmed":
                if proposal["confirmation_key"] != idempotency_key:
                    raise HTTPException(
                        409,
                        "Confirmation key conflict",
                    )

                return

            conn.execute(
                """
                UPDATE proposals
                SET status = 'confirmed',
                    confirmation_key = %s
                WHERE proposal_id = %s
                """,
                (idempotency_key, proposal_id),
            )

    except UniqueViolation:
        raise HTTPException(409, "Idempotency key conflict")


async def confirm_proposal(
    identity,
    session_id,
    proposal_id,
    idempotency_key,
    token,
):
    await asyncio.to_thread(
        prepare_confirmation,
        identity["user_id"],
        session_id,
        proposal_id,
        idempotency_key,
    )

    headers = {
        "Authorization": f"Bearer {token}",
        "Idempotency-Key": idempotency_key,
        "X-Tools-Write-Token": os.environ["TOOLS_WRITE_TOKEN"],
    }

    try:
        async with httpx.AsyncClient(
            timeout=CONFIG["limits"]["tool_timeout_seconds"]
        ) as client:

            response = await client.post(
                f"{TOOLS_BASE_URL.rstrip('/')}/tickets",
                json={"proposal_id": proposal_id},
                headers=headers,
            )

            response.raise_for_status()

            ticket = Ticket.model_validate(response.json())

    except httpx.TimeoutException:
        raise HTTPException(
            504,
            "Unknown execution result. Retry with the same key.",
        )

    except httpx.RequestError:
        raise HTTPException(
            502,
            "Tools API unavailable. Retry with the same key.",
        )

    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code

        raise HTTPException(
            status if 400 <= status < 500 else 502,
            "Ticket creation failed",
        )

    except ValueError:
        raise HTTPException(502, "Invalid Tools API response")

    return ticket.model_dump(mode="json")