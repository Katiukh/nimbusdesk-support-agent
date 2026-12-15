"""Actual baseline -> candidate -> baseline, retaining session and idempotent result."""
import json,subprocess,time
from pathlib import Path
from uuid import uuid4
import httpx
from tools.runtime import configure
from tools.evaluate import headers,dump

def main():
    configure();url='http://127.0.0.1:8000';session='release-'+uuid4().hex;key=uuid4().hex;payload={'session_id':session,'message':'Какой у меня тариф?'};rows=[]
    def switch(name):
        subprocess.run(['make','switch','CONFIG='+name],check=True)
    with httpx.Client(timeout=150,trust_env=False) as c:
        try:
            switch('baseline');r=c.post(url+'/chat',headers=headers('alice',key),json=payload);r.raise_for_status();first=r.json();assert first['config_version']=='baseline-v1';rows.append(first)
            switch('candidate');r=c.post(url+'/chat',headers=headers('alice',uuid4().hex),json={'session_id':session,'message':'А какая у нас квота?' });r.raise_for_status();second=r.json();assert second['config_version']=='candidate-v1';rows.append(second)
        finally:switch('baseline')
        r=c.post(url+'/chat',headers=headers('alice',key),json=payload);r.raise_for_status();replay=r.json();assert replay['request_id']==first['request_id'] and replay['answer']==first['answer'];rows.append(replay)
        r=c.post(url+'/chat',headers=headers('alice',uuid4().hex),json={'session_id':session,'message':'Повтори нашу квоту.'});r.raise_for_status();last=r.json();assert last['config_version']=='baseline-v1';rows.append(last)
    import psycopg
    from app.config import DB_CONFIG
    with psycopg.connect(**DB_CONFIG) as conn:
        count=conn.execute('SELECT COUNT(*) FROM messages WHERE user_id=%s AND session_id=%s',('alice',session)).fetchone()[0]
    assert count==6,count
    out=Path('reports/results');out.mkdir(exist_ok=True,parents=True);p=out/('release-'+session+'.json');dump(p,{'session':session,'message_count':count,'results':rows,'replay_equal':True});print(p)
if __name__=='__main__':main()
