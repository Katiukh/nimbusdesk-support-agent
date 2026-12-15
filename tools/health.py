"""Health from inside the release container; LLM checked separately."""
import httpx,sys
from tools.runtime import configure

def main():
    c=configure(); good=True
    import psycopg
    try:
        with psycopg.connect(**c.DB_CONFIG) as conn:
            x=conn.execute('SELECT COUNT(*) FROM document_chunks').fetchone()[0]
            conn.execute("SELECT '[1,2]'::vector <=> '[1,2]'::vector")
            good=x>0;print('PostgreSQL/pgvector:', 'OK' if good else 'empty index',x)
    except Exception as e:good=False;print('PostgreSQL/pgvector: FAIL',type(e).__name__)
    import os
    with httpx.Client(timeout=5,trust_env=False) as client:
        for name,url in [('Agent','http://agent:8000/health'),('Tools',c.TOOLS_BASE_URL+'/health'),('Jaeger',os.getenv('NIMBUS_JAEGER_URL','http://jaeger:16686')+'/api/services')]:
            try:r=client.get(url);print(name,r.status_code);good=good and r.is_success
            except httpx.HTTPError:print(name,'unavailable');good=False
        try:
            h={'Authorization':'Bearer '+os.environ['LLM_API_KEY']} if os.getenv('LLM_API_KEY') else {}
            r=client.get(c.LLM_BASE_URL+'/models',headers=h);print('LLM (separate):',r.status_code,'ready' if r.is_success else 'not ready')
        except httpx.HTTPError:print('LLM (separate): not ready')
    return 0 if good else 1
if __name__=='__main__':sys.exit(main())
