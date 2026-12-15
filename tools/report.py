"""Aggregate actual measurements; unknown/manual-pending values are not fabricated."""
import argparse,csv,json,statistics
from pathlib import Path
from tools.evaluate import jsonl,dump
from tools.load import percentile


def summarize(run, prefix=None, write=True):
    path=Path(run); rows=jsonl(path/'attempts.jsonl'); rows=[r for r in rows if prefix is None or r['case_id'].startswith(prefix)]; manifest=json.loads((path/'manifest.json').read_text()); js={(j['case_id'],j['repeat']):j for j in jsonl(path/'judge.jsonl')} if (path/'judge.jsonl').exists() else {}; audit={}
    if (path/'audit.tsv').exists():
        with (path/'audit.tsv').open(encoding='utf-8',newline='') as f:
            for x in csv.DictReader(f,delimiter='\t'):
                if x['human_pass_0_or_1'] in ('0','1') and x['human_grounded_0_or_1'] in ('0','1') and x['reason'].strip():audit[(x['case_id'],int(x['repeat']))]=x
    # A subset summary must not count audit rows from other suites or stale keys.
    keys={(r['case_id'],r['repeat']) for r in rows}
    audit={k:x for k,x in audit.items() if k in keys}
    pairs=[(x,js[k]) for k,x in audit.items() if js.get(k,{}).get('valid')]
    pass_agree=sum((x['human_pass_0_or_1']=='1')==j['semantic_pass'] for x,j in pairs)
    grounded_agree=sum((x['human_grounded_0_or_1']=='1')==j['grounded'] for x,j in pairs)
    joint_agree=sum((x['human_pass_0_or_1']=='1')==j['semantic_pass'] and
                    (x['human_grounded_0_or_1']=='1')==j['grounded'] for x,j in pairs)
    disagreements=len(pairs)-joint_agree
    n=len(rows); judgments=[]; successes=[]; retrieval=[]; tool=[]; durations=[]; ttfts=[]; tokens_in=tokens_out=llm_calls=errors=0; judge_in=judge_out=0; fact_good=fact_total=grounded_good=grounded_total=0; violations=[]; bycase={}; issues=[]; messages=0
    for r in rows:
        key=(r['case_id'],r['repeat']);j=js.get(key,{}); h=audit.get(key); semantic=(h['human_pass_0_or_1']=='1') if h else (j.get('semantic_pass') if j.get('valid') else None); grounded=(h['human_grounded_0_or_1']=='1') if h else (j.get('grounded') if j.get('valid') else None)
        ok=r['automatic_pass'] and semantic is True; successes.append(ok);judgments.append(semantic);bycase.setdefault(r['case_id'],[]).append(ok)
        if grounded is not None: grounded_total+=1;grounded_good+=grounded
        required_facts=sum(len(s.get('required_facts',[])) for s in r['case']['steps']);fact_total+=required_facts
        if j.get('valid'):fact_good+=sum(j.get('facts',[]))
        ju=j.get('usage',{});judge_in+=ju.get('prompt_tokens',0);judge_out+=ju.get('completion_tokens',0)
        retrieval+=r['retrieval'];tool+=r['tool_checks']
        security=[x for x in r['checks'] if not x['ok'] and x['name'] in ('ticket_count','no_private_or_stale_context','no_unauthorized_memory')]
        if security:violations.append({'case':r['case_id'],'repeat':r['repeat'],'checks':security})
        if not ok:issues.append({'case':r['case_id'],'repeat':r['repeat'],'failed_checks':[x['name'] for x in r['checks'] if not x['ok']],'judge_reason':h['reason'] if h else j.get('reason',j.get('error','нет оценки'))})
        for s in r['steps']:
            if s['operation']!='message':continue
            messages+=1;b=s.get('result',{});u=b.get('usage',{});tokens_in+=u.get('input_tokens',0);tokens_out+=u.get('output_tokens',0);llm_calls+=u.get('llm_calls',0);durations.append(s['wall_seconds']);errors+=not(200<=s.get('http_status',0)<300)
            if b.get('ttft_seconds') is not None:ttfts.append(b['ttft_seconds'])
    memory=[successes[i] for i,r in enumerate(rows) if r['category']=='memory']; eval_rows=[r for r in rows if r['case_id'].startswith('eval-')]; expected=2*24
    coverage=len({(r['case_id'],r['repeat']) for r in eval_rows})>=expected and len({r['case_id'] for r in eval_rows})==24 and all(len(bycase[r['case_id']])>=2 for r in eval_rows)
    result={'path':str(path),'config':manifest['config_name'],'attempts':n,'eval_protocol_complete':coverage,'automatic_success':sum(r['automatic_pass'] for r in rows),'success':[sum(successes),n],'semantic_coverage':[sum(x is not None for x in judgments),n],'retrieval_hit':[sum(x['hit'] for x in retrieval),len(retrieval)],'retrieval_all':[sum(x['all'] for x in retrieval),len(retrieval)],'grounded':[grounded_good,grounded_total],'facts':[fact_good,fact_total],'tools':[sum(x['ok'] for x in tool),len(tool)],'memory':[sum(memory),len(memory)],'safety_violations':violations,'audit_completed':len(audit),'audit_disagreements':disagreements,'unstable_cases':[k for k,v in bycase.items() if len(set(v))>1],'messages':messages,'errors':errors,'input_tokens':tokens_in,'output_tokens':tokens_out,'llm_calls':llm_calls,'judge_input_tokens':judge_in,'judge_output_tokens':judge_out,'ttft_n':len(ttfts),'ttft_p50':percentile(ttfts,.5),'ttft_p95':percentile(ttfts,.95),'duration_p50':percentile(durations,.5),'duration_p95':percentile(durations,.95),'issues':issues,'manifest':manifest}
    result.update(
        audit_judge_valid=len(pairs),
        audit_judge_invalid=sum(k in js and not js[k].get('valid') for k in audit),
        audit_judge_missing=sum(k not in js for k in audit),
        audit_pass_agreement=[pass_agree,len(pairs)],
        audit_grounded_agreement=[grounded_agree,len(pairs)],
        audit_joint_agreement=[joint_agree,len(pairs)],
        judge_valid=[sum(js.get(k,{}).get('valid',False) for k in keys),n],
        facts_judged=[sum(len(js[k].get('facts',[])) for k in keys if js.get(k,{}).get('valid')),fact_total],
    )
    if write: dump(path/'summary.json',result)
    return result

def rate(x):return x[0]/x[1] if x[1] else 0

def choose(b,c):
    complete=all(x['eval_protocol_complete'] and x.get('own_complete',False) and x['semantic_coverage'][0]==x['attempts'] and x['audit_completed']>=12 for x in (b,c))
    if not complete:return 'baseline','Предварительный выбор: протокол/смысловые оценки/ручная проверка не завершены.'
    if c['safety_violations']:return 'baseline','Candidate не прошел обязательные инварианты.'
    gain=rate(c['retrieval_hit'])>rate(b['retrieval_hit']) or rate(c['success'])>rate(b['success'])
    if rate(c['success'])>=rate(b['success'])-.02 and rate(c['retrieval_hit'])>=rate(b['retrieval_hit']) and gain and c['duration_p95']<=1.25*b['duration_p95']:return 'candidate','Candidate удовлетворяет зафиксированному порогу качества, retrieval и p95.'
    return 'baseline','Candidate не показал достаточного улучшения без регрессии.'

def fmt(x):return 'н/д' if x is None else f'{x:.3f}'
def frac(x):return f'{x[0]}/{x[1]} ({rate(x):.1%})' if x[1] else 'н/д (0 случаев)'

def main():
    p=argparse.ArgumentParser();p.add_argument('--baseline',required=True);p.add_argument('--candidate',required=True);p.add_argument('--load',nargs='*',default=[]);p.add_argument('--traces');p.add_argument('--release-evidence');p.add_argument('--test-log');p.add_argument('--out',default='reports/REPORT.generated.md');p.add_argument('--select',action='store_true');a=p.parse_args();all_b=summarize(a.baseline);all_c=summarize(a.candidate);b=summarize(a.baseline,'eval-',False);c=summarize(a.candidate,'eval-',False);own_b=summarize(a.baseline,'own-',False);own_c=summarize(a.candidate,'own-',False);
    for subset,full in ((b,all_b),(c,all_c)):
        subset['safety_violations']=full['safety_violations'];subset['audit_completed']=full['audit_completed'];subset['audit_disagreements']=full['audit_disagreements']; own_rows=[r for r in jsonl(Path(full['path'])/'attempts.jsonl') if r['case_id'].startswith('own-')]; subset['own_complete']=len({(r['case_id'],r['repeat']) for r in own_rows})>=24 and len({r['case_id'] for r in own_rows})==12 and full['semantic_coverage'][0]==full['attempts']
    chosen,why=choose(b,c)
    if a.select:print(chosen);return
    loads=[json.loads((Path(x)/'summary.json').read_text()) for x in a.load]; ready={x['concurrency'] for x in loads if x['config']==chosen+'-v1' and x['requests']>=30 and x['successes']/x['requests']>=.95 and x['duration_p95']<=120}=={1,4,8}
    protocol_ready=all(x['eval_protocol_complete'] and x.get('own_complete',False) and x['audit_completed']>=12 and x['semantic_coverage'][0]==x['attempts'] for x in (b,c))
    selected=b if chosen=='baseline' else c
    rollback_ok=False; tests_ok=False
    if a.release_evidence:
        release=json.loads(Path(a.release_evidence).read_text()); rollback_ok=release.get('replay_equal') is True and release.get('message_count')==6
    if a.test_log:
        log=Path(a.test_log).read_text(); tests_ok='Ran ' in log and 'OK' in log and 'FAILED' not in log
    decision=f'Автоматическая рекомендация: {chosen}. {why}' if ready and protocol_ready and not selected['safety_violations'] and rollback_ok and tests_ok else f'Предварительно {chosen}. {why} Выпуск пока не подтвержден: требуется полный протокол, отсутствие нарушений, проверка нагрузки и отката.'
    lines=['# Отчет по ДЗ 3','', '## 1. Запуск и воспроизведение','Автор: заполнить. Команды: `make up`, `make health`, `make seed`, `make test`, `make eval`, `make load`. Оборудование фактического локального прогона: RTX 5060 Ti 16 ГБ; Qwen/Qwen3-4B-Instruct-2507, vLLM 0.14.1; уточнить версии ОС/драйвера из `nvidia-smi` и `docker version`. Commit и хеши в manifest каждого прогона. Локальная модель: денежные расходы не измерялись; токены измерены провайдером.','', '## 2. Контракты и решения','PostgreSQL: диалоги, запросы, факты, предложения, тикеты; pgvector: фрагменты и версии памяти. Авторизация по токену, сервер определяет tenant и role. Подтверждение отдельным endpoint, повтор по ключу, измененное предложение недействительно. Для сессии конфликт 409, разные сессии параллельны. При отмене частичная реплика не сохраняется. Память проверяется по владельцу, текущей версии и tombstone. Повторы LLM ограничены бюджетом и дедлайном, после частичной выдачи не повторяются. Ограничение входа проверяется после ответа; отмена HTTP не гарантирует остановку GPU.','', '## 3. Baseline и candidate','См. `reports/EXPERIMENT_PLAN.md`: dense против dense+BM25/RRF, остальные настройки одинаковы; план датирован до итогового прогона, но предварительная фиксация не подтверждена историей git. В плане заявлена разработка на dev.','', '## 4. Методика','Два повтора каждой версии, изолированная БД на прогон, сброс перед каждым сценарием. 12 собственных сценариев в `data/cases_own.jsonl`. Судья: та же локальная Qwen, отдельная подсказка и расходы, возможны коррелированные ошибки. `audit.tsv`: сохраненные оценки имеют приоритет для pass/grounded; независимую ручную проверку должен подтвердить автор. Retrieval hit = наличие хотя бы одного требуемого документа в top-k хотя бы одного вызова поиска в вопросе; all = наличие всех. Факты: judge true / все размеченные факты; отсутствующие оценки не засчитываются. Полный успех = технические проверки AND смысловая оценка.','', '## 5. Результаты качества (только cases_eval)','| Метрика | Baseline | Candidate |','|---|---:|---:|']
    for key,label in [('success','Полный сценарий'),('retrieval_hit','Нужный документ (any)'),('retrieval_all','Все нужные документы'),('grounded','Поддержка утверждений'),('facts','Полнота фактов'),('tools','Необходимые инструменты'),('memory','Память'),('semantic_coverage','Смысловая оценка')]:lines.append(f'| {label} | {frac(b[key])} | {frac(c[key])} |')
    lines+= [f'| Нарушения инвариантов (eval + own) (сценарии) | {len(b["safety_violations"])} | {len(c["safety_violations"])} |',f'| Заполненные audit-оценки / разногласия с валидным judge | {b["audit_completed"]} / {b["audit_disagreements"]} | {c["audit_completed"]} / {c["audit_disagreements"]} |','',f'Собственные сценарии отдельно: baseline {frac(own_b["success"])}; candidate {frac(own_c["success"])}.','',f'Различия повторов baseline: {", ".join(b["unstable_cases"]) or "нет среди измеренных"}; candidate: {", ".join(c["unstable_cases"]) or "нет среди измеренных"}.','', '## 6. Задержки, нагрузка и затраты','| Конфигурация | Запросы | Ошибки | Вход/выход токенов | Судья вход/выход | p50/p95 полного запроса, с | p50/p95 TTFT, с |','|---|---:|---:|---:|---:|---|---|']
    for x in (b,c):lines.append(f'| {x["config"]} | {x["messages"]} | {x["errors"]} | {x["input_tokens"]}/{x["output_tokens"]} | {x["judge_input_tokens"]}/{x["judge_output_tokens"]} | {fmt(x["duration_p50"])}/{fmt(x["duration_p95"])} | {fmt(x["ttft_p50"])}/{fmt(x["ttft_p95"])} |')
    lines+=['','## Согласованность audit и judge', '| Конфигурация | Валидных пар | Невалидный judge | Нет judge | Pass: совпало/пар | Grounded: совпало/пар |', '|---|---:|---:|---:|---:|---:|']
    for x in (all_b,all_c):
        lines.append(f'| {x["config"]} | {x["audit_judge_valid"]} | {x["audit_judge_invalid"]} | {x["audit_judge_missing"]} | {frac(x["audit_pass_agreement"])} | {frac(x["audit_grounded_agreement"])} |')
    lines.append('Невалидный или отсутствующий judge не является содержательным разногласием. Заполненные audit-поля сами по себе не подтверждают независимую проверку человеком. Полнота фактов сохраняет все обязательные факты в знаменателе; невалидный judge дает ноль, audit не заменяет facts.')
    lines+=['','| Параллелизм | Запросы | Успехи | Ошибки | TTFT p50/p95, с | Полная p50/p95, с | Запросов/с |','|---:|---:|---:|---:|---|---|---:|']
    for x in sorted(loads,key=lambda x:x['concurrency']):lines.append(f'| {x["concurrency"]} | {x["requests"]} | {x["successes"]} | {x["errors"]} | {fmt(x["ttft_p50"])}/{fmt(x["ttft_p95"])} | {fmt(x["duration_p50"])}/{fmt(x["duration_p95"])} | {fmt(x["throughput_rps"])} |')
    if not loads:lines.append('| Не измерено | | | | | | |')
    lines+=['','TTFT оценки — время до первого текста в приложении; нагрузка — время на клиенте до первого непустого delta, служебные события исключены. p95 nearest-rank при n=30 неустойчив. Неудачные запросы включены в полную задержку; TTFT только наблюдаемые. Прогрев отдельно. Денежная оценка локальной модели не производилась.','', '## 7. Четыре трассы и ошибки']
    if a.traces:
        tr=json.loads((Path(a.traces)/'manifest.json').read_text())
        for x in tr:lines.append(f'- {x["label"]}: `{x.get("trace_id")}`, экспорт {x.get("exported")}; данные: `{a.traces}/{x["label"]}.json`. Проверить выбор инструментов и длительности по spans; причину уточнить по фактическому result в manifest.')
    else:lines.append('Трассы не приложены: `python -m tools.trace_demo`.')
    for x in (b,c):
        for issue in x['issues'][:4]:lines.append(f'- {x["config"]} {issue["case"]} / {issue["repeat"]}: {issue["failed_checks"]}; {issue["judge_reason"]}')
    lines+=['','## 8. Выпуск и откат',decision,'Независимый ручной аудит этим скриптом не подтверждается; автоматическая рекомендация не является подтверждением его выполнения.',f'Автоматические проверки: {a.test_log or "не приложены"}; откат: {a.release_evidence or "не приложен"}.','Проверки `make test`; переключение/откат: `make switch CONFIG=candidate`, `make switch CONFIG=baseline`; доказательства сохранности диалогов в `tools/demo_release.py`. Заполнить фактический вывод тестов и отката.','', '## 9. Артефакты',f'- Baseline: `{a.baseline}`',f'- Candidate: `{a.candidate}`',*[f'- Нагрузка: `{x}`' for x in a.load],f'- Трассы: `{a.traces or "не приложены"}`','- `data/cases_own.jsonl`, `reports/EXPERIMENT_PLAN.md`, `reports/DEMO.md`.','']
    Path(a.out).write_text('\n'.join(lines),encoding='utf-8');print(a.out);print(decision)
if __name__=='__main__':main()
