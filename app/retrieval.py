import re

from rank_bm25 import BM25Okapi

from app.config import CONFIG
from app.database import get_connection
from app.embeddings import encode


def tokenize(text: str):
    return re.findall(
        r"\w+(?:-\w+)*",
        text.lower(),
    )


def dense_search(query_vector, identity):
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT
                d.document_id,
                d.version,
                d.title,
                d.scope,
                d.tenant_id,
                d.source_kind,
                c.chunk_id,
                c.content,
                1 - (c.embedding <=> %s) AS dense_score

            FROM document_chunks c

            JOIN documents d
                ON c.document_id = d.document_id
                AND c.version = d.version

            WHERE d.status = 'current'

                AND NOT EXISTS (
                    SELECT 1
                    FROM documents newer
                    WHERE newer.document_id = d.document_id
                        AND newer.status = 'current'
                        AND newer.version > d.version
                )

                AND (
                    d.scope = 'public'

                    OR (
                        d.scope = 'tenant'
                        AND d.tenant_id = %s
                    )

                    OR (
                        d.scope = 'operator'
                        AND d.tenant_id = %s
                        AND %s = 'operator'
                    )
                )

            ORDER BY dense_score DESC,
                d.document_id,
                d.version,
                c.chunk_id
            """,
            (
                query_vector,
                identity["tenant_id"],
                identity["tenant_id"],
                identity["role"],
            ),
        ).fetchall()

    return rows


def hybrid_search(query: str, documents, rrf_k: int):
    if not documents:
        return []

    corpus = [
        tokenize(doc["content"])
        for doc in documents
    ]

    query_tokens = tokenize(query)

    bm25 = BM25Okapi(corpus)
    bm25_scores = bm25.get_scores(query_tokens)

    # Rank by dense similarity
    dense_ranks = {
        i: rank
        for rank, i in enumerate(
            range(len(documents)),
            start=1,
        )
    }

    # Include documents with lexical matches
    query_terms = set(query_tokens)

    lexical_indices = [
        i
        for i, tokens in enumerate(corpus)
        if query_terms.intersection(tokens)
    ]

    lexical_indices.sort(
        key=lambda i: (-bm25_scores[i], i)
    )

    bm25_ranks = {
        i: rank
        for rank, i in enumerate(
            lexical_indices,
            start=1,
        )
    }

    # Reciprocal Rank Fusion
    results = []

    for i, doc in enumerate(documents):
        score = 1 / (rrf_k + dense_ranks[i])

        if i in bm25_ranks:
            score += 1 / (rrf_k + bm25_ranks[i])

        results.append({
            **doc,
            "bm25_score": float(bm25_scores[i]),
            "dense_rank": dense_ranks[i],
            "bm25_rank": bm25_ranks.get(i),
            "score": score,
        })

    return sorted(
        results,
        key=lambda doc: doc["score"],
        reverse=True,
    )


def search_knowledge(
    query: str,
    identity: dict,
    config=None,
):
    config = config or CONFIG
    settings = config["retrieval"]

    method = settings["method"]
    top_k = settings["top_k"]

    query_vector = encode(query)

    documents = dense_search(
        query_vector,
        identity,
    )

    if method == "dense":
        results = [
            {
                **doc,
                "score": float(doc["dense_score"]),
            }
            for doc in documents
        ]

    elif method == "hybrid":
        results = hybrid_search(
            query,
            documents,
            settings["rrf_k"],
        )

    else:
        raise ValueError(
            f"Unknown retrieval method: {method}"
        )

    return results[:top_k]