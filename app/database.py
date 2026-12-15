from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row
from pgvector.psycopg import register_vector

from app.config import DB_CONFIG


@contextmanager
def get_connection():
    with psycopg.connect(
        **DB_CONFIG,
        row_factory=dict_row,
    ) as conn:
        register_vector(conn)
        yield conn


def get_identity(user_id: str):
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT user_id, tenant_id, role
            FROM identities
            WHERE user_id = %s
            """,
            (user_id,),
        ).fetchone()

    if row is None:
        raise ValueError("Unknown user")

    return row