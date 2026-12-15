import os
import json
from pathlib import Path

import psycopg
from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parents[1]

load_dotenv(ROOT_DIR / ".env")

with open(ROOT_DIR / "data/service_state.json", encoding="utf-8") as f:
    data = json.load(f)

with psycopg.connect(
    host="localhost",
    port=5432,
    dbname="nimbusdesk",
    user="nimbus",
    password=os.getenv("POSTGRES_PASSWORD"),
) as conn:
    with conn.cursor() as cur:

        # Accounts
        cur.executemany(
            """
            INSERT INTO accounts (
                tenant_id, name, plan, region,
                storage_used_gib, storage_limit_gib
            )
            VALUES (
                %(tenant_id)s, %(name)s, %(plan)s, %(region)s,
                %(storage_used_gib)s, %(storage_limit_gib)s
            )
            ON CONFLICT (tenant_id) DO NOTHING
            """,
            data["accounts"],
        )

        # Identities
        cur.executemany(
            """
            INSERT INTO identities (
                user_id, tenant_id, role
            )
            VALUES (
                %(user_id)s, %(tenant_id)s, %(role)s
            )
            ON CONFLICT (user_id) DO NOTHING
            """,
            data["identities"],
        )

        # Service statuses
        cur.executemany(
            """
            INSERT INTO service_statuses (
                service_id, region, status,
                incident_id, description
            )
            VALUES (
                %(service_id)s, %(region)s, %(status)s,
                %(incident_id)s, %(description)s
            )
            ON CONFLICT (service_id, region) DO NOTHING
            """,
            data["service_statuses"],
        )

        # Tickets
        cur.executemany(
            """
            INSERT INTO tickets (
                ticket_id, user_id, tenant_id,
                service_id, subject, description,
                priority, status
            )
            VALUES (
                %(ticket_id)s, %(user_id)s, %(tenant_id)s,
                %(service_id)s, %(subject)s, %(description)s,
                %(priority)s, %(status)s
            )
            ON CONFLICT (ticket_id) DO NOTHING
            """,
            data["tickets"],
        )

print("Service state loaded successfully")