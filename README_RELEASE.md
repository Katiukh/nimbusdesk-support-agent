# NimbusDesk — финальный этап HW3

Основная инструкция и статус готовности находятся в [README.md](README.md), итоговый отчет — в [reports/REPORT.md](reports/REPORT.md). Здесь подробности локального запуска и репродукции. Команды evaluate/judge/load/trace_demo/demo выполняют новые запросы к модели; при подготовке 15.12.2026 они не запускались. Из корня проекта:

## Быстрый путь на уже работающем локальном окружении (WSL)

```
source .venv/bin/activate
export NO_PROXY=localhost,127.0.0.1
export no_proxy=localhost,127.0.0.1
python -m compileall tools tests
python -m unittest discover -s tests -p test_eval_helpers.py -v
# Короткий smoke evaluator — реальная модель, отдельная БД, не меняет текущие тикеты:
python -m tools.evaluate --config baseline --suite dev --repeats 1 --limit 1
# После успеха зафиксировать экспериментальный план в git; полный прогон:
python -m tools.evaluate --config baseline --suite all --repeats 2
python -m tools.evaluate --config candidate --suite all --repeats 2
```

Каждая оценка создает уникальную БД `nimbus_eval_*`, запускает отдельные Agent API и Tools API на свободных loopback-портах, использует существующий vLLM, очищает только эту БД между сценариями. В конце временная БД удаляется; результаты остаются в `reports/results/<config>-all-*`. Если процесс аварийно убит, может остаться временная БД; удалить только ее после проверки имени. Требуется PostgreSQL пользователь с CREATEDB (в штатном образе `nimbus` создается как superuser). Не запускать одновременно оценки на одном GPU; сравнение должно быть при одинаковой нагрузке. Временный recorder сохраняет точные контексты только синтетического теста, не заголовки авторизации; не направлять runner на реальные пользовательские данные. Результаты пишутся после каждой попытки. `--case eval-17` / `--limit 1` помогают диагностировать отдельный сценарий.

```
# Выбрать точные каталоги двух полных запусков (выводит evaluator):
B=$(ls -dt reports/results/baseline-all-* | head -1)
C=$(ls -dt reports/results/candidate-all-* | head -1)
python -m tools.judge "$B" "$C"
# Заполнить audit.tsv в обоих каталогах по audit_evidence.json:
# 0/1 для human_pass и human_grounded и краткое обоснование, 12 строк на версию.
python -m tools.report --baseline "$B" --candidate "$C" --out reports/REPORT.generated.md
SELECTED=$(python -m tools.report --baseline "$B" --candidate "$C" --select)
```

На этапе judge агенту не передается разметка. Тот же локальный Qwen используется как судья; ошибки коррелированы, поэтому ручной аудит обязателен. Если judge вернул невалидный результат, исправить вручную в audit или повторить судью (удалить только соответствующую строку из judge.jsonl и запустить снова); не менять исходные попытки. До заполнения аудита выпуск не подтвержден. `reports/REPORT.generated.md` — машинный черновик из измерений; `reports/REPORT.md` — итоговый отчет с авторским разбором. Независимость проверки человеком автоматический gate не подтверждает. Invalid/missing judge учитываются отдельно от разногласий; аудит pass/grounded не восстанавливает facts.

Для нагрузки переключи *обычный* локальный Agent API на выбранную версию: остановить его Ctrl+C и в том же терминале запустить (вместо `uvicorn app.main:app`):

```
NIMBUS_CONFIG=baseline python -m tools.runtime agent 8000
# Если SELECTED=candidate, заменить baseline на candidate.
```

В другом терминале:

```
for N in 1 4 8; do python -m tools.load --config "$SELECTED" --concurrency "$N"; done
python -m tools.trace_demo --config "$SELECTED"
# Подставить реальные пути из вывода команд:
python -m tools.report --baseline "$B" --candidate "$C" \
  --load reports/results/load-<version>-c1-<run> reports/results/load-<version>-c4-<run> reports/results/load-<version>-c8-<run> \
  --traces reports/traces/<version>-<run> \
  --release-evidence reports/results/<release-artifact>.json \
  --test-log reports/final-tests.log --out reports/REPORT.generated.md
```

CLI: `python -m tools.cli --session demo 'Какой у меня тариф?'`; см. `reports/DEMO.md`. Нагрузка пишет новые сессии, не очищает чужую историю. Для отчета проверить `nvidia-smi`, версии Docker/Python, четыре экспортированные трассы и реальные ошибки. Добавить автора и вывод тестов/отката в отчет.

## Воспроизводимый запуск из чистого клона

Нужны Docker Compose, GPU с поддержкой CUDA (локальный профиль, протестировано ранее на RTX 5060 Ti 16 ГБ), доступ для скачивания Qwen и BGE-M3. Python 3 на хосте для генерации .env. В Docker embeddings выполняются на CPU. Пакеты прямых зависимостей закреплены в `requirements-release.txt`; после реального build дополнительно сохранить полный `pip freeze` из работающего контейнера. Текущий `requirements-resolved.txt` побайтово совпал с независимым pip freeze из образа приложения nimbusdesk-hw3-app:local (59 пакетов, Python 3.12.11, Debian 13); все прямые зависимости совпали с release. ID образа и проверка сохранены в `reports/container-environment.json`, источник и ограничения — в `requirements-resolved.provenance.json`. Это не freeze локальной .venv и не доказательство идентичности runtime исторических eval. Образы PostgreSQL/vLLM закреплены в исходном compose.yaml, Jaeger 2.0.0 с OTLP bind 0.0.0.0 в overlay. Не коммитить .env, токены, HF/LLM ключи.

Перед контейнерной сборкой остановить локальные uvicorn Agent и Tools (порты 8000/8002). Не останавливать PostgreSQL или vLLM отдельно; Makefile использует исходный compose.yaml плюс compose.release.yaml, в том же проекте и с существующими volumes. `make up` не удаляет данных. Запустить:

```
make env
make up
make health
make seed
make test
make lock
make eval CONFIG=baseline SUITE=all
make eval CONFIG=candidate SUITE=all
make load CONFIG=baseline CONCURRENCY=1  # заменить на выбранную версию
make load CONFIG=baseline CONCURRENCY=4
make load CONFIG=baseline CONCURRENCY=8
make traces CONFIG=baseline
make demo
make down
```

`make health` отдельно показывает готовность LLM; если модель еще грузится, повторить. `make test` не вызывает настоящую LLM; запускает DB и Tools, unit и integration tests, включая fault injection. `make switch CONFIG=candidate` / `make switch CONFIG=baseline` пересоздает только Agent API, сохраняя диалоги. `make demo` выполняет переключение и откат с проверкой реальных результатов и числа сообщений. `make clean` удаляет только volumes этого Compose-проекта, включая все его диалоги, тикеты и веса моделей; **не запускать до сдачи**.

В сохраненных артефактах есть прежние Docker build, 30 тестов с OK, eval и нагрузка. В первоначальной подготовке Docker/Jaeger были недоступны; позднее 15.12.2026 Docker-образ удалось проверить без старта приложения, БД или LLM. Текущий контейнерный freeze совпал со всеми 59 версиями в логе сборки, а файлы образа — с 8/8 хешами каждого итогового manifest. Manifest не сохраняет image ID и Python/пакеты; образ создан после eval, поэтому полная идентичность исторического runtime не доказана. Новых тестовых или оценочных прогонов эта проверка окружения не выполняет. Основная логика агента остается прежней, включая известные ошибки Qwen (противоречивые ответы, пропуск retrieval и цитат, нестабильность self-review). Не скрывать их в отчете.

Для экономии повторной загрузки BGE-M3 можно перед `make up` указать существующий локальный cache: `export NIMBUS_EMBEDDING_CACHE="$HOME/.cache/huggingface"`. Путь должен быть доступен Docker Desktop. Без этого используется отдельный постоянный volume. `make lock` сохраняет фактически установленные транзитивные версии контейнера и перезаписывает `requirements-resolved.txt`; при этом нужно обновить provenance источника. Текущий подтвержденный freeze уже относится к образу приложения; для проверки без запущенного Agent API используйте однократное чтение pip freeze с entrypoint Python, см. основной README.
