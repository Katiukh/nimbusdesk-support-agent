from app.config import CONFIG
from app.database import get_connection


def ensure_session(conn, user_id, session_id):
    conn.execute(
        """
        INSERT INTO sessions (user_id, session_id)
        VALUES (%s, %s)
        ON CONFLICT DO NOTHING
        """,
        (user_id, session_id),
    )


def load_history(
    user_id,
    session_id,
    max_messages=None,
):
    if max_messages is None:
        max_messages = CONFIG["history"]["max_messages"]

    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT role, content
            FROM messages
            WHERE user_id = %s
                AND session_id = %s
            ORDER BY message_id DESC
            LIMIT %s
            """,
            (user_id, session_id, max_messages),
        ).fetchall()

    return list(reversed(rows))


def save_turn(
    conn,
    user_id,
    session_id,
    message,
    answer,
):
    ensure_session(conn, user_id, session_id)

    conn.execute(
        """
        INSERT INTO messages (
            user_id,
            session_id,
            role,
            content
        )
        VALUES
            (%s, %s, 'user', %s),
            (%s, %s, 'assistant', %s)
        """,
        (
            user_id,
            session_id,
            message,
            user_id,
            session_id,
            answer,
        ),
    )