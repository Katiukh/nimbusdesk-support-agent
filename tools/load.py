"""Real SSE load, fixed mixture, unique sessions, client TTFT, raw measurements."""
import argparse
import asyncio
import json
import math
import time
from pathlib import Path
from uuid import uuid4
import httpx
from tools.runtime import configure
from tools.evaluate import headers, dump, append

MIX=[('alice','Какой у меня тариф?'),('alice','Каков максимальный размер файла на Team?'),('boris','В каком состоянии сейчас вход в нашей организации?'),('alice','Проверь статус моего T100.'),('boris','Как долго доступна корзина на Business?'),('alice','Можно ли открыть публичную ссылку в нашей организации?')]

def percentile(values,p):
    if not values:return None
    a=sorted(values); return a[max(0,math.ceil(p*len(a))-1)]

async def request(client,url,index,phase,version):
    user,message=MIX[index%len(MIX)]; started=time.perf_counter(); first=None; result=None; error=None; event=None; fragments=[]; status=None
    try:
        async with client.stream('POST',url+'/chat/stream',headers=headers(user,uuid4().hex),json={'session_id':'load-'+uuid4().hex,'message':message}) as r:
            status=r.status_code; r.raise_for_status()
            async for line in r.aiter_lines():
                if line.startswith('event:'): event=line[6:].strip()
                elif line.startswith('data:'):
                    data=json.loads(line[5:].strip())
                    if event=='delta':
                        text=data.get('text',''); fragments.append(text)
                        if first is None and text.strip(): first=time.perf_counter()-started
                    elif event=='done': result=data
                    elif event=='error': error=data
    except Exception as exc: error={'type':type(exc).__name__,'detail':str(exc)}
    ok=bool(result and not error and result.get('config_version')==version and ''.join(fragments)==result.get('answer') and first is not None)
    if not ok and error is None:error={'detail':'missing done, text mismatch or config mismatch'}
    return {'index':index,'phase':phase,'user_id':user,'message':message,'ok':ok,'http_status':status,'error':error,'ttft_seconds':first,'wall_seconds':time.perf_counter()-started,'result':result}

async def main_async(a):
    c=configure(a.config); version=c.CONFIG['version']; out=Path(a.out).resolve()/f'load-{a.config}-c{a.concurrency}-{time.strftime("%Y%m%d-%H%M%S")}-{uuid4().hex[:6]}';out.mkdir(parents=True)
    dump(out/'manifest.json',{'version':version,'config':c.CONFIG,'concurrency':a.concurrency,'requests':a.requests,'warmup':a.warmup,'mix':MIX,'percentile':'nearest rank; p95 unstable for n=30'})
    async with httpx.AsyncClient(timeout=httpx.Timeout(c.CONFIG['limits']['request_timeout_seconds']+30),trust_env=False,limits=httpx.Limits(max_connections=a.concurrency,max_keepalive_connections=a.concurrency)) as client:
        for i in range(a.warmup): append(out/'warmup.jsonl',await request(client,a.url,i,'warmup',version))
        sem=asyncio.Semaphore(a.concurrency)
        async def run(i):
            async with sem:
                row=await request(client,a.url,i,'measured',version); append(out/'requests.jsonl',row); print(f'{i+1}/{a.requests}: {row["ok"]} {row["wall_seconds"]:.2f}s',flush=True);return row
        started=time.perf_counter(); rows=await asyncio.gather(*(run(i) for i in range(a.requests))); elapsed=time.perf_counter()-started
    good=[r for r in rows if r['ok']]; ttft=[r['ttft_seconds'] for r in rows if r['ttft_seconds'] is not None]; dur=[r['wall_seconds'] for r in rows]
    result={'config':version,'concurrency':a.concurrency,'requests':len(rows),'successes':len(good),'errors':len(rows)-len(good),'elapsed_seconds':elapsed,'throughput_rps':len(rows)/elapsed,'success_rps':len(good)/elapsed,'ttft_n':len(ttft),'ttft_p50':percentile(ttft,.5),'ttft_p95':percentile(ttft,.95),'duration_p50':percentile(dur,.5),'duration_p95':percentile(dur,.95)};dump(out/'summary.json',result);print(json.dumps(result,indent=2));print(out)

def main():
    p=argparse.ArgumentParser();p.add_argument('--config',choices=['baseline','candidate'],required=True);p.add_argument('--url',default='http://127.0.0.1:8000');p.add_argument('--concurrency',type=int,required=True);p.add_argument('--requests',type=int,default=30);p.add_argument('--warmup',type=int,default=3);p.add_argument('--out',default='reports/results');a=p.parse_args()
    if min(a.concurrency,a.requests,a.warmup)<1:p.error('positive counts required')
    asyncio.run(main_async(a))
if __name__=='__main__':main()
