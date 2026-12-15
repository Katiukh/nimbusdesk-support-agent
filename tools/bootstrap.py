"""Idempotent schema, state and index initialization; no destructive operations."""
import json
from pathlib import Path
from tools.runtime import configure, ROOT


def seed_state(conn):
    state = json.loads((ROOT/'data/service_state.json').read_text())
    for table in ('accounts','identities','service_statuses','tickets'):
        for row in state[table]:
            fields = list(row)
            conn.execute(f"INSERT INTO {table} ({','.join(fields)}) VALUES ({','.join(['%s']*len(fields))}) ON CONFLICT DO NOTHING", tuple(row[x] for x in fields))


def init_schema(c):
    import psycopg
    with psycopg.connect(**c.DB_CONFIG) as conn:
        if conn.execute("SELECT to_regclass('public.documents')").fetchone()[0] is None:
            conn.execute((ROOT/'db/schema.sql').read_text())
        required=('accounts','identities','tickets','service_statuses','documents','document_chunks','sessions','messages','requests','memory','memory_vectors','proposals','idempotency_keys')
        missing=[t for t in required if conn.execute('SELECT to_regclass(%s)',('public.'+t,)).fetchone()[0] is None]
        if missing: raise RuntimeError('Incomplete DB schema: '+', '.join(missing))
        conn.execute('ALTER TABLE requests ADD COLUMN IF NOT EXISTS result JSONB')
        conn.execute('ALTER TABLE proposals ADD COLUMN IF NOT EXISTS confirmation_key TEXT')
        conn.execute('CREATE UNIQUE INDEX IF NOT EXISTS proposals_confirmation_key_idx ON proposals(user_id,confirmation_key)')
        seed_state(conn)


def seed_index(c):
    import psycopg
    from pgvector.psycopg import register_vector
    from sentence_transformers import SentenceTransformer
    documents = [json.loads(x) for x in (ROOT/'data/knowledge.jsonl').read_text().splitlines() if x.strip()]
    with psycopg.connect(**c.DB_CONFIG) as conn:
        register_vector(conn)
        # Skip exact unchanged chunks, but re-index changed text under same version.
        todo = []
        for d in documents:
            content = d['title']+'\n'+d['text']
            row = conn.execute('SELECT content FROM document_chunks WHERE document_id=%s AND version=%s AND chunk_id=0',(d['document_id'],d['version'])).fetchone()
            if row is None or row[0] != content:
                todo.append((d,content))
            fields = list(d)
            conn.execute(f"INSERT INTO documents ({','.join(fields)}) VALUES ({','.join(['%s']*len(fields))}) ON CONFLICT (document_id,version) DO UPDATE SET "+','.join(f'{k}=EXCLUDED.{k}' for k in fields if k not in ('document_id','version')),tuple(d[k] for k in fields))
        if todo:
            embedding = c.CONFIG['embedding']
            model = SentenceTransformer(embedding.get('model','BAAI/bge-m3'), device=embedding.get('device','cpu'))
            vectors = model.encode([t for _,t in todo], normalize_embeddings=True,batch_size=8,show_progress_bar=False)
            for (d,content),v in zip(todo,vectors):
                conn.execute('INSERT INTO document_chunks(document_id,version,chunk_id,content,embedding) VALUES (%s,%s,0,%s,%s) ON CONFLICT(document_id,version,chunk_id) DO UPDATE SET content=EXCLUDED.content,embedding=EXCLUDED.embedding',(d['document_id'],d['version'],content,v))
    print(f'Indexed {len(documents)} documents; recomputed {len(todo)} embeddings',flush=True)

if __name__ == '__main__':
    c=configure(); init_schema(c); seed_index(c)
