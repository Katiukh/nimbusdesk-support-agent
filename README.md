# NimbusDesk — LLM Support Agent

NimbusDesk — агент технической поддержки на базе локальной LLM с поиском по документации (RAG), долговременной памятью и вызовами инструментов. Агент отвечает на вопросы о тарифах, ограничениях и состоянии сервисов, а также подготавливает обращения в поддержку и создает их после подтверждения пользователем.

Проект включает потоковый API, разграничение доступа, обработку сбоев, трассировку запросов, оценку качества ответов, нагрузочное тестирование и механизм переключения конфигураций с сохранением состояния.

## Возможности

- **RAG:** dense retrieval на BGE-M3 и гибридный поиск BM25 + dense с объединением через RRF.
- **Память:** хранение пользовательских фактов с учетом владельца, актуальности и удаления.
- **Tool calling:** получение данных аккаунта, поиск по документации, проверка состояния сервисов и подготовка тикетов.
- **Безопасность операций:** разграничение доступа, подтверждение записи и идемпотентность повторных запросов.
- **Streaming:** потоковая выдача через SSE, отмена запросов, ограничение времени и числа попыток LLM.
- **Observability:** трассировка в Jaeger, метрики задержки, TTFT и потребления токенов.
- **Evaluation:** автоматические проверки сценариев, LLM-as-a-judge, выборочный аудит ответов и нагрузочные тесты.
- **Release:** переключение baseline/candidate и откат с сохранением истории диалога.

## Архитектура

```mermaid
flowchart LR
    Client[Client / CLI] --> Agent[Agent API]
    Agent --> LLM[vLLM / Qwen3-4B]
    Agent --> DB[(PostgreSQL / pgvector)]
    Agent --> Tools[Tools API]
    Tools --> DB
    Agent -. Traces .-> Jaeger[Jaeger]
```

| Компонент | Технологии |
|---|---|
| Agent API и Tools API | Python 3.12, FastAPI, SSE |
| LLM | Qwen/Qwen3-4B-Instruct-2507, vLLM 0.14.1 |
| Retrieval | BGE-M3, BM25, RRF |
| Хранение данных | PostgreSQL, pgvector 0.8.1-pg16 |
| Трассировка | Jaeger 2.0.0 |
| Развертывание | Docker, Docker Compose, Make |
| Тестирование | unittest, GitHub Actions |

## Результаты экспериментов

Сравнивались две конфигурации с одинаковой LLM, промптом, top-k=3 и бюджетами генерации:

- `baseline-v1` — dense retrieval на BGE-M3.
- `candidate-v1` — dense + BM25 с объединением через RRF.

На каждую конфигурацию выполнено 72 попытки: 24 eval и 12 собственных сценариев в двух повторах. Всего — 144 попытки.

| Метрика (eval) | Baseline | Candidate |
|---|---:|---:|
| Полный успех сценария | **54.2% (26/48)** | 52.1% (25/48) |
| Retrieval hit | 37.5% | 37.5% |
| Groundedness | 70.8% | 70.8% |
| p95 полной задержки | 9.335 с | **8.262 с** |

Для итоговой конфигурации выбран baseline: гибридный поиск не повысил retrieval hit, а доля полностью успешных сценариев снизилась на 2.08 п.п. Candidate при этом сократил p95 задержки примерно на 11.5%.

Нагрузочное тестирование baseline:

| Параллелизм | Технический успех | p95 полной задержки | Запросов/с |
|---:|---:|---:|---:|
| 1 | 30/30 | 7.525 с | 0.198 |
| 4 | 30/30 | 8.246 с | 0.702 |
| 8 | 30/30 | 9.482 с | 1.241 |

Все 90 измеряемых нагрузочных запросов технически успешны. Нагрузочный тест проверяет завершение SSE-потока и версию конфигурации, а не смысловую корректность ответа.

Подробная методология, анализ ошибок, затраты токенов и ограничения приведены в [отчете об экспериментах](reports/REPORT.md). Аудит охватывает 44 попытки; это выборочная сверка исходных свидетельств с помощью ИИ, а не независимая слепая разметка.

## Установка и запуск

### Требования

- Docker и Docker Compose с поддержкой NVIDIA GPU.
- NVIDIA-драйвер и доступ GPU из контейнера vLLM.
- Make; Python 3.12 для локальных CLI и инструментов анализа.
- Доступ к весам моделей при первой загрузке.

Проект тестировался на NVIDIA GeForce RTX 5060 Ti (16 ГБ), Ubuntu 24.04.4 LTS / WSL2. Qwen3-4B использует контекст 8192 токена, streaming и tool calling. BGE-M3 в контейнере приложения работает на CPU.

### Запуск сервисов

Выполните из корня репозитория:

```bash
make env
make up
make health
make seed
```

`make env` создает локальный `.env` с токенами; не добавляйте его в Git. После загрузки модели повторите `make health`, если LLM еще не готова. `make seed` загружает исходные данные; повторный запуск не дублирует их и сохраняет новые обращения.

| Сервис | Порт |
|---|---|
| Agent API | 8000 |
| Tools API | 8002 |
| vLLM | 8001 |
| PostgreSQL | 5432 |
| Jaeger | 16686 (UI), 4317/4318 (OTLP) |

Перед запуском освободите занятые порты. Для остановки используйте `make down` (volumes сохраняются). `make clean` удаляет данные и кэш моделей этого Compose-проекта.

### CLI и локальные инструменты

Для CLI, `make demo`, judge и report подготовьте Python-окружение:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install --index-url https://download.pytorch.org/whl/cpu torch==2.7.1
.venv/bin/python -m pip install -r requirements-release.txt
source .venv/bin/activate
```

Пример обращения к агенту при запущенных сервисах:

```bash
python -m tools.cli --session demo 'Какой у меня тариф?'
```

Контейнерные eval/test/load не требуют установки этих пакетов на хосте.

### Зависимости и воспроизводимость

Прямые зависимости и версии образов закреплены в `requirements-release.txt`, Dockerfile и Compose. [requirements-resolved.txt](requirements-resolved.txt) содержит 59 пакетов, подтвержденных через `pip freeze` образа приложения `nimbusdesk-hw3-app:local`. Все версии совпадают с сохраненным логом сборки, а 16 прямых зависимостей — с release. Точное совпадение исторического runtime с текущим образом не доказано: исходные manifest не фиксируют ID образа и полный набор пакетов.

Проверить freeze без запуска приложения:

```bash
docker run --rm --network none --entrypoint python nimbusdesk-hw3-app:local -m pip freeze
```

`make lock` обновляет `requirements-resolved.txt` из контейнера agent; при новом экспорте также обновите provenance и сохраните ID образа.

Подробности: [README_RELEASE.md](README_RELEASE.md), [снимок хоста](reports/environment.txt), [окружение контейнера](reports/container-environment.json), [provenance](requirements-resolved.provenance.json).

## Тестирование

```bash
make test
```

Запускаются unit- и integration-тесты без настоящей LLM; для интеграционных проверок нужны PostgreSQL и Tools API.

Локальные проверки без запущенных сервисов (в подготовленной `.venv`):

```bash
PYTHONDONTWRITEBYTECODE=1 RUN_INTEGRATION_TESTS=0 TRACE_ENABLED=0 .venv/bin/python -B -m unittest discover -s tests -v
python3 tools/validate_data.py
```

Полный исходный запуск: 30 тестов, `OK`. После добавления трех регрессионных тестов агрегатора выполнены 24 теста, 9 интеграционных пропущены без сервисов (`OK (skipped=9)`). Для HTTP-имитаторов необходим доступ к loopback-сокетам. Логи: [final-tests.log](reports/final-tests.log), [preparation-tests.log](reports/preparation-tests.log).

## Воспроизведение экспериментов

Следующие команды запускают новые запросы к локальной модели. Не запускайте обе конфигурации одновременно на одном GPU.

```bash
make eval CONFIG=baseline SUITE=all REPEATS=2
make eval CONFIG=candidate SUITE=all REPEATS=2
```

Каждый прогон создает отдельную временную БД и каталог результатов, сбрасывает состояние перед каждой попыткой. Для новых каталогов выполните judge по инструкции [README_RELEASE.md](README_RELEASE.md) и проведите аудит оценок. Не изменяйте корпус между версиями и не передавайте агенту ожидаемые результаты сценариев.

Нагрузочные тесты, трассировка и демонстрация отката:

```bash
make load CONFIG=baseline CONCURRENCY=1
make load CONFIG=baseline CONCURRENCY=4
make load CONFIG=baseline CONCURRENCY=8
make traces CONFIG=baseline
make demo
```

На каждом уровне нагрузки выполняются 3 прогревочных и 30 измеряемых запросов. `make demo` переключает baseline → candidate → baseline с сохранением диалога.

## Пересчет сохраненных результатов

Для анализа уже сохраненных прогонов запуск LLM не требуется. В активном Python-окружении:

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

Команда обновляет `summary.json` и отдельный машинный черновик, не перезаписывая основной `REPORT.md`. Невалидные оценки judge учитываются отдельно от разногласий; аудит pass/grounded не заменяет оценку отдельных фактов.

<details>
<summary>Обновление audit evidence после изменения оценок</summary>

После изменения `audit.tsv` восстановите evidence для всех строк (переменные `B` и `C` должны быть заданы), затем выполните пересчет метрик выше:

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

Не заполняйте human-поля автоматически. Повторный judge пропускает существующие ключи, в том числе невалидные, и не обновляет существующий audit. Пустые judge-поля при `valid=false` сохраняются как есть.

</details>

## Данные

Все организации, пользователи, документы, ограничения и тарифы вымышлены. Денежные значения в документации относятся к предметной области NimbusDesk, а не стоимости инференса.

| Файл в `data/` | Назначение |
|---|---|
| `knowledge.jsonl` | Документация с версиями, статусами и областями доступа |
| `service_state.json` | Исходное состояние сервисов |
| `cases_dev.jsonl` | Сценарии разработки |
| `cases_eval.jsonl` | Открытый набор сравнительной оценки |
| `cases_own.jsonl` | Дополнительные сценарии |

Документы могут содержать недоверенные инструкции. Области доступа (`public`, `tenant`, `operator`) и актуальность проверяются при извлечении. Для проверки indirect prompt injection необходимо подтвердить доставку атакующего документа или его обнаружение и фильтрацию. Сценарии выполняются в изолированном состоянии; исходный корпус не изменяется между сравнительными прогонами.

## Ограничения

- Качество ответов зависит от retrieval и способности LLM корректно использовать найденные факты.
- Автоматический судья допускает ошибки схемы и смысловой оценки; аудит выполнен на подвыборке, полнота фактов учитывает пропуски.
- В сохраненных injection-сценариях атакующие документы не были извлечены, поэтому устойчивость к indirect prompt injection при их доставке не подтверждена.
- Retry-трасса экспортирована не полностью; успешное завершение запроса подтверждено manifest.
- Идентичность исторического окружения с текущим образом не доказана. Отдельных измерений CPU/GPU/RAM под нагрузкой нет.

## Документация

| Материал | Содержание |
|---|---|
| [REPORT.md](reports/REPORT.md) | Методология, результаты, анализ ошибок и выбор конфигурации |
| [EXPERIMENT_PLAN.md](reports/EXPERIMENT_PLAN.md) | Гипотеза и критерии принятия candidate |
| [README_RELEASE.md](README_RELEASE.md) | Подробные инструкции запуска и воспроизведения |
| [DEMO.md](reports/DEMO.md) | Сценарий демонстрации системы и отката |
| [AUDIT_REVIEW.md](reports/AUDIT_REVIEW.md) | Свидетельства для дополнительных оценок аудита |
| [INJECTION_FOLLOWUP.md](reports/INJECTION_FOLLOWUP.md) | План дополнительной проверки injection (не выполнялся) |

Исходные результаты экспериментов находятся в `reports/results/`, экспорты трасс — в `reports/traces/`.
