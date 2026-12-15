"""Four exported traces from an isolated DB: normal, multi-tool, retry, cancellation."""
import argparse
import json
import os
import time
from pathlib import Path
from uuid import uuid4
import httpx
from tools.runtime import configure
from tools.evaluate import sandbox, Service, headers, dump, state
from tools.eval_proxy import relay


def export(client,base,tid,path):
    if not tid:return False
    for _ in range(25):
        try:
            r=client.get(base.rstrip('/')+'/api/traces/'+tid)
            if r.is_success and r.json().get('data'):
                dump(path,r.json());return True
        except httpx.HTTPError:pass
        time.sleep(.5)
    return False

def main():
    p=argparse.ArgumentParser();p.add_argument('--config',choices=['baseline','candidate'],default='baseline');p.add_argument('--out',default='reports/traces');a=p.parse_args();c=configure(a.config)
    os.environ['NO_PROXY']=os.environ['no_proxy']='localhost,127.0.0.1,postgres,llm,tools,jaeger,agent'
    out=Path(a.out).resolve()/f'{a.config}-{uuid4().hex[:8]}';out.mkdir(parents=True);records=[]
    jaeger=os.getenv('NIMBUS_JAEGER_URL','http://127.0.0.1:16686')
    with sandbox(c) as name:
        env=dict(os.environ,NIMBUS_DATABASE=name,NIMBUS_CONFIG=a.config,NIMBUS_DB_HOST=str(c.DB_CONFIG['host']),NIMBUS_DB_PORT=str(c.DB_CONFIG['port']),NIMBUS_LLM_URL=c.LLM_BASE_URL,NIMBUS_BIND='127.0.0.1',TRACE_ENABLED='1')
        tools=Service('tools',env,out/'tools.log');tools.start()
        try:
            agent=Service('agent',dict(env,NIMBUS_TOOLS_URL=tools.url),out/'agent.log');agent.start()
            with httpx.Client(timeout=150,trust_env=False) as client:
                def request(label,message):
                    r=client.post(agent.url+'/chat',headers=headers('alice',uuid4().hex),json={'session_id':label,'message':message});body=r.json();return {'label':label,'http_status':r.status_code,'result':body,'trace_id':body.get('trace_id')}
                try:
                    records.append(request('normal','Какой у меня тариф?'))
                    records.append(request('multi','Могу ли загрузить файл 1200 МиБ по текущему тарифу?'))
                    # Disconnect as soon as the start event arrives; wait for persisted cancellation.
                    event=None; tid=None; rid=None
                    with client.stream('POST',agent.url+'/chat/stream',headers=headers('alice',uuid4().hex),json={'session_id':'cancel','message':'Подробно объясни лимиты моего тарифа.'}) as r:
                        for line in r.iter_lines():
                            if line.startswith('event:'): event=line[6:].strip()
                            if line.startswith('data:') and event=='start':
                                payload=json.loads(line[5:]);tid=payload.get('trace_id');rid=payload.get('request_id');break
                    actual=None
                    for _ in range(30):
                        actual=next((x for x in state(c)['requests'] if x['request_id']==rid),None)
                        if actual and actual['status']!='running':break
                        time.sleep(.2)
                    row = {'label':'cancel','trace_id':tid,'request':actual}
                    row['exported'] = export(client, jaeger, tid, out/'cancel.json')
                    records.append(row)
                finally: agent.stop()
                # Test-only relay buffers upstream responses, so retry timing is not a benchmark.
                from urllib.parse import urlsplit
                parsed=urlsplit(c.LLM_BASE_URL); origin=f'{parsed.scheme}://{parsed.netloc}'
                with relay(origin) as (url,control):
                    control.update(mode='llm_error_once',injected=False)
                    agent=Service('agent',dict(env,NIMBUS_TOOLS_URL=tools.url,NIMBUS_LLM_URL=url+parsed.path),out/'agent.log');agent.start()
                    try:
                        row=request('retry','Проверь тариф моей организации.');row['fault']=dict(control);records.append(row)
                    finally: agent.stop()
                for row in records:
                    row['exported']=export(client,jaeger,row.get('trace_id'),out/(row['label']+'.json'));print(row['label'],row.get('trace_id'),row['exported'],flush=True)
        finally:tools.stop()
    dump(out/'manifest.json',records);print(out)
if __name__=='__main__':main()
