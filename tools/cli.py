"""Minimal authenticated SSE client. No secrets printed."""
import argparse,json,os
from uuid import uuid4
import httpx
from tools.runtime import configure
from tools.evaluate import headers

def main():
    p=argparse.ArgumentParser();p.add_argument('--user',default='alice',choices=['alice','anton','boris','olga']);p.add_argument('--session',default='cli');p.add_argument('--url',default='http://127.0.0.1:8000');p.add_argument('--key');p.add_argument('message',nargs='?');p.add_argument('--confirm');p.add_argument('--remember',nargs=2);p.add_argument('--update',nargs=2);p.add_argument('--delete');a=p.parse_args();configure()
    with httpx.Client(timeout=150,trust_env=False) as client:
        key=a.key or uuid4().hex;h=headers(a.user,key)
        if a.confirm:r=client.post(a.url+'/confirm',headers=h,json={'session_id':a.session,'proposal_id':a.confirm})
        elif a.remember:r=client.post(a.url+'/memory',headers=h,json={'memory_key':a.remember[0],'value':a.remember[1]})
        elif a.update:r=client.patch(a.url+'/memory/'+a.update[0],headers=h,json={'value':a.update[1]})
        elif a.delete:r=client.delete(a.url+'/memory/'+a.delete,headers=h)
        else:
            event=None;message=a.message or input('> ')
            with client.stream('POST',a.url+'/chat/stream',headers=h,json={'session_id':a.session,'message':message}) as stream:
                stream.raise_for_status()
                for line in stream.iter_lines():
                    if line.startswith('event:'):event=line[6:].strip()
                    if line.startswith('data:'):
                        data=json.loads(line[5:]);print(data.get('text',''),end='',flush=True) if event=='delta' else print('\n'+str(event)+': '+json.dumps(data,ensure_ascii=False),flush=True)
            return
        print(r.status_code,json.dumps(r.json(),ensure_ascii=False,indent=2));r.raise_for_status()
if __name__=='__main__':main()
