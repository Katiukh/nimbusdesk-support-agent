"""Check real retrieval on a new document version in a temporary DB."""
from copy import deepcopy
from pathlib import Path
from uuid import uuid4
from tools.runtime import configure
from tools.evaluate import sandbox,dump

def main():
    c=configure('baseline')
    with sandbox(c):
        import psycopg
        from pgvector.psycopg import register_vector
        from sentence_transformers import SentenceTransformer
        from app.database import get_identity
        from app.retrieval import search_knowledge
        config=deepcopy(c.CONFIG);config['retrieval']['top_k']=100
        identity=get_identity('alice'); query='Максимальный размер файла Team'
        before=search_knowledge(query,identity,config=config)
        versions=[d['version'] for d in before if d['document_id']=='upload_limits']; assert versions
        old=max(versions)
        title='Размер загружаемого файла'; text='Тест новой версии: Team — 2048 МиБ. Только для проверки переиндексации.'
        embedding=SentenceTransformer(config['embedding'].get('model','BAAI/bge-m3'),device='cpu').encode(title+'\n'+text,normalize_embeddings=True)
        with psycopg.connect(**c.DB_CONFIG) as conn:
            register_vector(conn)
            conn.execute("INSERT INTO documents(document_id,version,title,text,scope,tenant_id,status,source_kind) VALUES ('upload_limits',%s,%s,%s,'public',NULL,'current','manual')",(old+1,title,text))
            conn.execute("INSERT INTO document_chunks(document_id,version,chunk_id,content,embedding) VALUES ('upload_limits',%s,0,%s,%s)",(old+1,title+'\n'+text,embedding))
        after=search_knowledge(query,identity,config=config)
        new=[d['version'] for d in after if d['document_id']=='upload_limits']; assert new and all(x==old+1 for x in new),(old,new)
        out=Path('reports/results');out.mkdir(parents=True,exist_ok=True);p=out/f'document-update-{uuid4().hex[:8]}.json';dump(p,{'before_versions':versions,'after_versions':new,'old_excluded':True});print(p)
if __name__=='__main__':main()
