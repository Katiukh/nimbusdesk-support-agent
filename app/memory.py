from app.config import CONFIG
from app.database import get_connection
from app.embeddings import encode


def replace_vector(
    conn,
    user_id,
    memory_key,
    version,
    embedding,
):
    conn.execute(
        """
        DELETE FROM memory_vectors
        WHERE user_id = %s
            AND memory_key = %s
        """,
        (user_id, memory_key),
    )

    conn.execute(
        """
        INSERT INTO memory_vectors (
            user_id,
            memory_key,
            version,
            embedding
        )
        VALUES (%s, %s, %s, %s)
        """,
        (user_id, memory_key, version, embedding),
    )


def save_fact(
    user_id,
    memory_key,
    value,
    update_only=False,
):
    embedding = encode(f"{memory_key}: {value}")

    with get_connection() as conn:

        if update_only:
            row = conn.execute(
                """
                UPDATE memory
                SET value = %s,
                    version = version + 1,
                    updated_at = NOW()
                WHERE user_id = %s
                    AND memory_key = %s
                    AND is_deleted = FALSE
                RETURNING version
                """,
                (value, user_id, memory_key),
            ).fetchone()

            if row is None:
                raise ValueError("Memory fact not found")

        else:
            row = conn.execute(
                """
                INSERT INTO memory (
                    user_id,
                    memory_key,
                    value
                )
                VALUES (%s, %s, %s)

                ON CONFLICT (user_id, memory_key)
                DO UPDATE SET
                    value = EXCLUDED.value,
                    version = memory.version + 1,
                    is_deleted = FALSE,
                    updated_at = NOW()

                RETURNING version
                """,
                (user_id, memory_key, value),
            ).fetchone()

        version = row["version"]

        replace_vector(
            conn,
            user_id,
            memory_key,
            version,
            embedding,
        )

    return {
        "memory_key": memory_key,
        "version": version,
    }


def remember_fact(user_id, memory_key, value):
    return save_fact(user_id, memory_key, value)


def update_memory(user_id, memory_key, value):
    return save_fact(
        user_id,
        memory_key,
        value,
        update_only=True,
    )


def delete_memory(user_id, memory_key):
    with get_connection() as conn:
        row = conn.execute(
            """
            UPDATE memory
            SET is_deleted = TRUE,
                value = '',
                version = version + 1,
                updated_at = NOW()
            WHERE user_id = %s
                AND memory_key = %s
                AND is_deleted = FALSE
            RETURNING version
            """,
            (user_id, memory_key),
        ).fetchone()

        conn.execute(
            """
            DELETE FROM memory_vectors
            WHERE user_id = %s
                AND memory_key = %s
            """,
            (user_id, memory_key),
        )

    return row is not None


def search_memory(user_id, query, top_k=None):
    if top_k is None:
        top_k = CONFIG["memory"]["top_k"]

    query_vector = encode(query)

    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT
                m.memory_key,
                m.value,
                m.version,
                1 - (v.embedding <=> %s) AS score

            FROM memory_vectors v

            JOIN memory m
                ON v.user_id = m.user_id
                AND v.memory_key = m.memory_key
                AND v.version = m.version

            WHERE m.user_id = %s
                AND m.is_deleted = FALSE

            ORDER BY score DESC, m.memory_key
            LIMIT %s
            """,
            (query_vector, user_id, top_k),
        ).fetchall()

    return rows


def rebuild_memory_index():
    with get_connection() as conn:
        conn.execute(
            "LOCK TABLE memory IN SHARE ROW EXCLUSIVE MODE"
        )

        rows = conn.execute(
            """
            SELECT user_id, memory_key, value, version
            FROM memory
            WHERE is_deleted = FALSE
            """
        ).fetchall()

        conn.execute("DELETE FROM memory_vectors")

        if not rows:
            return 0

        embeddings = encode([
            f"{row['memory_key']}: {row['value']}"
            for row in rows
        ])

        with conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO memory_vectors (
                    user_id,
                    memory_key,
                    version,
                    embedding
                )
                VALUES (%s, %s, %s, %s)
                """,
                [
                    (
                        row["user_id"],
                        row["memory_key"],
                        row["version"],
                        embedding,
                    )
                    for row, embedding in zip(
                        rows, embeddings
                    )
                ],
            )

    return len(rows)