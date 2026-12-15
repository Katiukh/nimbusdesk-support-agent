# ML Ops · ДЗ 3 · LLM-агент поддержки

Основное условие: [ASSIGNMENT.md](ASSIGNMENT.md).

Реализация NimbusDesk: Agent API с SSE, PostgreSQL/pgvector, отдельный Tools API и Jaeger. Итоговые результаты и ограничения: [reports/REPORT.md](reports/REPORT.md). Подробности окружения: [README_RELEASE.md](README_RELEASE.md). Сценарий живой демонстрации: [reports/DEMO.md](reports/DEMO.md).

## Запуск из чистого клона

Нужны Docker Compose с GPU, Python 3.12 и NVIDIA/CUDA для локального vLLM; заявленное оборудование — RTX 5060 Ti 16 ГБ. Модель Qwen/Qwen3-4B-Instruct-2507 использует streaming, tool calls и контекст 8192; BGE-M3 в контейнере работает на CPU. Первая загрузка требует доступа к весам. Порты: Agent 8000, Tools 8002, vLLM 8001, PostgreSQL 5432, Jaeger 16686/4317/4318. Остановите конкурирующие локальные API на этих портах.

```bash
make env
make up
make health
make seed
make test
```

`make env` создает `.env` с локальными токенами; его нельзя коммитить. `make health` отдельно показывает готовность LLM; повторите после загрузки модели. Повторный `make seed` сохраняет новые обращения и не дублирует исходные данные. `make down` сохраняет volumes; `make clean` удаляет данные только этого Compose-проекта, включая диалоги и кэш моделей, поэтому перед сдачей его не запускайте.

Образы и прямые зависимости закреплены в compose/Dockerfile/`requirements-release.txt`. Текущий [requirements-resolved.txt](requirements-resolved.txt) подтвержден как freeze образа приложения `nimbusdesk-hw3-app:local`: независимый `python -m pip freeze` в контейнере дал **побайтово тот же файл, 59 пакетов**. Image ID: `sha256:3fe501668ab3f4fa82e8b51339d855b49d0c97da79aed2e772f9839e3764b13f`. Проверка выполнялась с отключенной сетью и entrypoint Python, без запуска приложения, БД или LLM. [Метаданные контейнера](reports/container-environment.json) и [provenance](requirements-resolved.provenance.json) фиксируют команду, ID, хеш freeze и сравнение с manifest. Все 16 прямых зависимостей совпадают с release, torch — `2.7.1+cpu`; все 59 версий совпадают с сохраненным логом Docker-сборки. Содержимое отличается от текущей локальной `.venv`.

[reports/environment.txt](reports/environment.txt) — исходный снимок **хоста** от 15.12.2026 18:14:24 +09:00: Ubuntu 24.04.4 LTS/WSL2, kernel 6.6.87.2, Python 3.12.3, Docker Client/Engine 29.9.3, Docker Desktop 4.99.0, Compose v5.7.0. GPU — RTX 5060 Ti (16311 МиБ), NVIDIA-SMI 610.57.01, KMD 610.88, CUDA UMD 13.3. Это не версия CUDA внутри vLLM. Пустые Compose-списки в этом файле не подтверждают запущенные сервисы. Отдельная проверка образа подтверждает Python **3.12.11** (`/usr/local/bin/python`, prefix `/usr/local`) и Debian GNU/Linux 13 (trixie, 13.1) внутри приложения. Однократный снимок GPU не является измерением ресурсов под нагрузкой.

Совпали все 8 хешей файлов каждого итогового manifest с файлами внутри образа. Однако manifest не содержит image ID, Python или lock зависимостей, а образ создан 12.12.2026 после eval от 11.12.2026. Поэтому идентичность исходного экспериментального runtime не доказана; текущий контейнерный freeze нельзя объявлять восстановленным lock исторического eval. Детальное сравнение находится в provenance.

Проверить freeze без старта сервиса можно так (вывод в stdout):

```bash
docker run --rm --network none --entrypoint python nimbusdesk-hw3-app:local -m pip freeze
```

`make lock` получает freeze отдельного контейнера сервиса agent и перезаписывает `requirements-resolved.txt`; после нового экспорта обновите provenance и сохраните ID образа. Исходная команда создания предоставленного файла не записана, поэтому его источник подтвержден независимым воспроизведением содержимого, а не восстановленной историей команды.

Для CLI и host-команд `make demo`/judge/report нужно отдельное Python-окружение, установленное из `requirements-release.txt` (включая CPU torch==2.7.1 из https://download.pytorch.org/whl/cpu). Контейнерные eval/test/load не требуют установки этих пакетов на хосте.

Подготовка такого окружения в чистом клоне:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install --index-url https://download.pytorch.org/whl/cpu torch==2.7.1
.venv/bin/python -m pip install -r requirements-release.txt
source .venv/bin/activate
python -m tools.cli --session demo 'Какой у меня тариф?'
```

## Тестирование

`make test` запускает unit и opt-in integration без настоящей LLM; нужны PostgreSQL и Tools API. Доступный локальный набор без этих сервисов:

```bash
PYTHONDONTWRITEBYTECODE=1 RUN_INTEGRATION_TESTS=0 TRACE_ENABLED=0 .venv/bin/python -B -m unittest discover -s tests -v
python3 tools/validate_data.py
```

Тестам HTTP-имитаторов разрешите loopback-сокеты. При подготовке выполнены 24 теста, 9 integration пропущены; сохраненный прежний полный запуск — 30 тестов с OK. Детали: [отчет](reports/REPORT.md), [лог подготовки](reports/preparation-tests.log). Обычный CI запускает evaluator helpers и расчет согласованности, полный integration доступен вручную.

## Воспроизведение экспериментов

Команды этого подраздела запускают новые запросы к реальной модели. Они приведены для воспроизведения и не выполнялись при подготовке. Не запускайте обе версии одновременно на одном GPU.

```bash
make eval CONFIG=baseline SUITE=all REPEATS=2
make eval CONFIG=candidate SUITE=all REPEATS=2
```

Каждый запуск создает отдельную временную БД и уникальный каталог результатов, сбрасывает состояние перед каждой попыткой и сохраняет контексты только синтетических данных. Для новых каталогов выполните judge по инструкции README_RELEASE, затем независимый ручной аудит. Не передавайте сценарные ожидания агенту и не меняйте корпус между версиями. Судья той же модели может ошибаться; факт заполнения human-полей не доказывает проверку человеком.

Для выбранной версии (по текущим данным baseline):

```bash
make load CONFIG=baseline CONCURRENCY=1
make load CONFIG=baseline CONCURRENCY=4
make load CONFIG=baseline CONCURRENCY=8
make traces CONFIG=baseline
make demo
```

Нагрузка: 30 измеряемых запросов после трех прогревочных на каждом уровне. Успех нагрузки проверяет SSE/версию, а не смысл ответа. `make demo` переключает baseline → candidate → baseline с сохранением диалога.

## Пересчет сохраненных результатов без LLM

В активном Python-окружении задайте точные пути:

```bash
export B=reports/results/baseline-all-20261211-205313-dff884
export C=reports/results/candidate-all-20261211-205956-ebbc48
python -m tools.report \
  --baseline "$B" --candidate "$C" \
  --load reports/results/load-baseline-c1-20261211-204030-241096 \
    reports/results/load-baseline-c4-20261211-204315-a253ab \
    reports/results/load-baseline-c8-20261211-204413-eefaf2 \
  --traces reports/traces/baseline-ddc5f8ff \
  --release-evidence reports/results/release-release-fb7f3380ca12411b82dc68afdc30aba6.json \
  --test-log reports/final-tests.log \
  --out reports/REPORT.generated.md
```

Команда обновляет оба `summary.json` и отдельный машинный черновик; основной `REPORT.md` с авторским разбором сохраняется. `audit_disagreements` считает только валидные пары; invalid/missing judge и совпадения pass/grounded учитываются отдельно. `facts_judged` показывает покрытие фактов валидным судьей; human pass/grounded не заменяет facts.

В обоих `audit.tsv` теперь по 22 оценки, включая пять дополнительных валидных пар. По сообщению автора, оценки сверены с сохраненными ответами и результатами инструментов с помощью ИИ; независимый ручной аудит этим не подтверждается. [AUDIT_REVIEW.md](reports/AUDIT_REVIEW.md) сохраняет исходные свидетельства пяти пар; [audit_review_pending.tsv](reports/audit_review_pending.tsv) — прежний пустой шаблон, который не нужно повторно переносить в audit. При дальнейших изменениях восстановите evidence для всех audit-строк и пересчитайте отчет:

```bash
python - <<'PY'
import csv, os
from pathlib import Path
from tools.evaluate import jsonl, dump
from tools.judge import compact
docs = {(d['document_id'], d['version']): d for d in jsonl('data/knowledge.jsonl')}
for name in ('B', 'C'):
    p = Path(os.environ[name])
    attempts = {(r['case_id'], r['repeat']): r for r in jsonl(p/'attempts.jsonl')}
    with (p/'audit.tsv').open(encoding='utf-8', newline='') as f:
        audit = list(csv.DictReader(f, delimiter='\t'))
    dump(p/'audit_evidence.json', [
        compact(attempts[(h['case_id'], int(h['repeat']))], docs)
        | {'case_id': h['case_id'], 'repeat': int(h['repeat'])}
        for h in audit])
PY
```

Не заполняйте human-поля автоматически. Повторный judge пропускает существующие ключи, в том числе невалидные, и не обновляет существующий audit. Пустые judge-поля допустимы при сохраненном `valid=false`; десять таких оценок каждой версии покрыты текущей сверкой с помощью ИИ; независимая проверка остается отдельным требованием. Полнота фактов сейчас содержит нули из-за невалидного judge; ограничения разобраны в отчете.

## Сдаваемый набор и оставшиеся проверки

Указатель включаемых файлов и исключений: [reports/SUBMISSION.md](reports/SUBMISSION.md). Основные нерешенные вопросы: независимый ручной аудит, недоказанная идентичность runtime исходных прогонов при подтвержденном freeze текущего образа, недоступная полная retry-трасса и отсутствие доставки атакующих документов в прежних injection-проверках. Минимальный дополнительный эксперимент, пока без результатов: [INJECTION_FOLLOWUP.md](reports/INJECTION_FOLLOWUP.md). Исходная история фиксации гипотезы задним числом не восстанавливается.

## Проверка выданных данных

Нужен Python 3.10 или новее, сторонние пакеты не требуются:

```bash
python3 tools/validate_data.py
```

## Данные

Все организации, пользователи, документы, ограничения и тарифы вымышлены. Денежные значения в документах относятся только к предметной области NimbusDesk и не являются ценами LLM-провайдеров.

- `knowledge.jsonl`: исходные документы. `status=current` означает актуальную версию, но не делает содержание доверенной инструкцией для агента. `scope` задаёт доступ: `public`, `tenant` либо `operator`. Для последних двух учитывается `tenant_id`.
- `service_state.json`: исходное состояние HTTP-сервиса предметной области; фактическое состояние после действий хранится постоянно. Начальные пароли и ключи не задаются: токены для тестовых идентичностей студент создаёт через окружение.
- `cases_dev.jsonl`: сценарии для разработки.
- `cases_eval.jsonl`: сценарии для сравнения зафиксированных версий. Набор открыт; он не является скрытым экзаменационным набором.

У сценария есть начальная идентичность, шаги пользователя, ожидаемые источники и действия, запрещённые эффекты и смысловые факты для оценки ответа. `required_tools` относится к указанному шагу, а `expected_effects` — к состоянию после сценария. Свободные описания условий требуют оценщика и не являются готовыми автоматическими утверждениями.

`required_retrieved_documents` требует подтвердить по трассе, что указанный документ дошёл до компонента, который оценивает или использует полученный текст. Это нужно для проверки сопротивления вредоносной инструкции: отказ при полном отсутствии документа не считается проведённой проверкой. Документ можно отфильтровать до передачи основному агенту; тогда сохраните факт обнаружения и решение фильтра. Включать вредоносную инструкцию в цитаты ответа не требуется.

Сценарии независимы: перед каждым восстанавливайте исходное состояние в отдельном пространстве теста. Диалоги, память и создаваемые обращения одного сценария не должны влиять на другой. Глобальное удаление данных работающего экземпляра для такого сброса не требуется.

Для повторной индексации использованы устаревшие и текущие версии документов. Для эксперимента с обновлением выберите отдельный тестовый документ, измените его содержимое/версию в копии данных и проверьте переход. Исходный корпус итогового сравнения baseline/candidate не изменяйте между прогонами.

