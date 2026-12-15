import os
import json
import hashlib

from secrets import compare_digest
from uuid import uuid5, NAMESPACE_URL

from fastapi import FastAPI, Depends, HTTPException, Header

from app.auth import authenticate
from app.database import get_connection

from tools_service.schemas import (
    Account,
    ServiceID,
    ServiceStatus,
    Ticket,
    CreateTicket,
)


app = FastAPI(title="NimbusDesk Tools API")


@app.get("/health")
def health():
    with get_connection() as conn:
        conn.execute("SELECT 1")

    return {"status": "ok"}


@app.get("/account", response_model=Account)
def get_account(identity: dict = Depends(authenticate)):
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT *
            FROM accounts
            WHERE tenant_id = %s
            """,
            (identity["tenant_id"],),
        ).fetchone()

    if row is None:
        raise HTTPException(404, "Account not found")

    return row


@app.get(
    "/services/{service_id}",
    response_model=ServiceStatus,
)
def get_service_status(
    service_id: ServiceID,
    identity: dict = Depends(authenticate),
):
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT s.*
            FROM service_statuses s

            JOIN accounts a
                ON a.region = s.region

            WHERE a.tenant_id = %s
                AND s.service_id = %s
            """,
            (
                identity["tenant_id"],
                service_id,
            ),
        ).fetchone()

    if row is None:
        raise HTTPException(404, "Service not found")

    return row


@app.get("/tickets/{ticket_id}", response_model=Ticket)
def get_ticket(
    ticket_id: str,
    identity: dict = Depends(authenticate),
):
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT *
            FROM tickets

            WHERE ticket_id = %s
                AND tenant_id = %s
                AND (
                    user_id = %s
                    OR %s = 'operator'
                )
            """,
            (
                ticket_id,
                identity["tenant_id"],
                identity["user_id"],
                identity["role"],
            ),
        ).fetchone()

    if row is None:
        raise HTTPException(404, "Ticket not found")

    return row


@app.post("/tickets", response_model=Ticket)
def create_ticket(
    body: CreateTicket,
    identity: dict = Depends(authenticate),
    idempotency_key: str = Header(
        alias="Idempotency-Key",
        min_length=1,
        max_length=128,
    ),
    write_token: str | None = Header(
        default=None,
        alias="X-Tools-Write-Token",
    ),
):
    expected_token = os.getenv("TOOLS_WRITE_TOKEN")

    if (
        not expected_token
        or not write_token
        or not compare_digest(
            write_token.encode(),
            expected_token.encode(),
        )
    ):
        raise HTTPException(403, "Write access denied")

    user_id = identity["user_id"]
    tenant_id = identity["tenant_id"]

    with get_connection() as conn:

        # Serialize ticket creation for this user
        conn.execute(
            """
            SELECT user_id
            FROM identities
            WHERE user_id = %s
            FOR UPDATE
            """,
            (user_id,),
        )

        # Only confirmed proposals are executable
        proposal = conn.execute(
            """
            SELECT *
            FROM proposals
            WHERE proposal_id = %s
                AND user_id = %s
                AND status = 'confirmed'
            """,
            (body.proposal_id, user_id),
        ).fetchone()

        if proposal is None:
            raise HTTPException(
                409,
                "No confirmed proposal",
            )

        payload = {
            "proposal_id": body.proposal_id,
            "service_id": proposal["service_id"],
            "subject": proposal["subject"],
            "description": proposal["description"],
            "priority": proposal["priority"],
        }

        payload_hash = hashlib.sha256(
            json.dumps(
                payload,
                sort_keys=True,
                ensure_ascii=False,
            ).encode()
        ).hexdigest()

        # Check previous execution
        previous = conn.execute(
            """
            SELECT payload_hash, ticket_id
            FROM idempotency_keys
            WHERE user_id = %s
                AND idempotency_key = %s
            """,
            (user_id, idempotency_key),
        ).fetchone()

        if previous is not None:

            if previous["payload_hash"] != payload_hash:
                raise HTTPException(
                    409,
                    "Idempotency key conflict",
                )

            return conn.execute(
                """
                SELECT *
                FROM tickets
                WHERE ticket_id = %s
                """,
                (previous["ticket_id"],),
            ).fetchone()

        # Stable ticket ID for the same proposal
        ticket_id = "T-" + uuid5(
            NAMESPACE_URL,
            "nimbusdesk:" + body.proposal_id,
        ).hex

        ticket = conn.execute(
            """
            SELECT *
            FROM tickets
            WHERE ticket_id = %s
            """,
            (ticket_id,),
        ).fetchone()

        if ticket is None:

            if proposal["service_id"] not in (
                "upload", "auth", "search"
            ):
                raise HTTPException(
                    422,
                    "Invalid service",
                )

            # P1 requires a confirmed service outage
            if proposal["priority"] == "P1":
                service = conn.execute(
                    """
                    SELECT s.status
                    FROM service_statuses s
                    JOIN accounts a
                        ON a.region = s.region
                    WHERE a.tenant_id = %s
                        AND s.service_id = %s
                    """,
                    (
                        tenant_id,
                        proposal["service_id"],
                    ),
                ).fetchone()

                if (
                    service is None
                    or service["status"] != "outage"
                ):
                    raise HTTPException(
                        409,
                        "P1 requires confirmed outage",
                    )

            ticket = conn.execute(
                """
                INSERT INTO tickets (
                    ticket_id,
                    user_id,
                    tenant_id,
                    service_id,
                    subject,
                    description,
                    priority,
                    status
                )
                VALUES (
                    %s, %s, %s, %s,
                    %s, %s, %s, 'open'
                )
                RETURNING *
                """,
                (
                    ticket_id,
                    user_id,
                    tenant_id,
                    proposal["service_id"],
                    proposal["subject"],
                    proposal["description"],
                    proposal["priority"],
                ),
            ).fetchone()

        # Persist execution result
        conn.execute(
            """
            INSERT INTO idempotency_keys (
                user_id,
                idempotency_key,
                payload_hash,
                ticket_id
            )
            VALUES (%s, %s, %s, %s)
            """,
            (
                user_id,
                idempotency_key,
                payload_hash,
                ticket_id,
            ),
        )

    return ticket