import os
import json
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from pgvector.psycopg import register_vector
from sentence_transformers import SentenceTransformer


ROOT_DIR = Path(__file__).resolve().parents[1]
MODEL_NAME = "BAAI/bge-m3"

load_dotenv(ROOT_DIR / ".env")


# Load documents
with open(ROOT_DIR / "data/knowledge.jsonl", encoding="utf-8") as f:
    documents = [json.loads(line) for line in f if line.strip()]

print(f"Loaded {len(documents)} documents")


# Load embedding model
model = SentenceTransformer(MODEL_NAME, device="cpu")


# Prepare texts and compute embeddings
texts = [
    doc["title"] + "\n" + doc["text"]
    for doc in documents
]

embeddings = model.encode(
    texts,
    batch_size=8,
    normalize_embeddings=True,
    show_progress_bar=True,
)

print(f"Embeddings shape: {embeddings.shape}")


# Connect to PostgreSQL
with psycopg.connect(
    host="localhost",
    port=5432,
    dbname="nimbusdesk",
    user="nimbus",
    password=os.getenv("POSTGRES_PASSWORD"),
) as conn:

    register_vector(conn)

    with conn.cursor() as cur:

        # Insert documents
        cur.executemany(
            """
            INSERT INTO documents (
                document_id, version, title, text,
                scope, tenant_id, status, source_kind
            )
            VALUES (
                %(document_id)s, %(version)s,
                %(title)s, %(text)s,
                %(scope)s, %(tenant_id)s,
                %(status)s, %(source_kind)s
            )
            ON CONFLICT (document_id, version)
            DO UPDATE SET
                title = EXCLUDED.title,
                text = EXCLUDED.text,
                scope = EXCLUDED.scope,
                tenant_id = EXCLUDED.tenant_id,
                status = EXCLUDED.status,
                source_kind = EXCLUDED.source_kind
            """,
            documents,
        )

        # Prepare chunks
        chunks = [
            (
                doc["document_id"],
                doc["version"],
                0,
                text,
                embedding,
            )
            for doc, text, embedding in zip(
                documents, texts, embeddings
            )
        ]

        # Insert chunks and embeddings
        cur.executemany(
            """
            INSERT INTO document_chunks (
                document_id, version, chunk_id,
                content, embedding
            )
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (document_id, version, chunk_id)
            DO UPDATE SET
                content = EXCLUDED.content,
                embedding = EXCLUDED.embedding
            """,
            chunks,
        )

print("Knowledge base indexed successfully")