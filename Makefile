SHELL := /bin/bash
CONFIG ?= baseline
CONCURRENCY ?= 4
SUITE ?= eval
REPEATS ?= 2
PROFILE ?= local
COMPOSE = docker compose -f compose.yaml -f compose.release.yaml --profile $(PROFILE)
export CONFIG
.PHONY: env up health seed test eval load switch down clean traces demo lock

env:
	python3 -m tools.make_env

up: env
	$(COMPOSE) build agent tools
	$(COMPOSE) up -d --wait postgres jaeger
	$(COMPOSE) run --rm --no-deps agent python -m tools.bootstrap
	$(COMPOSE) up -d llm
	$(COMPOSE) up -d --wait tools agent
	@echo 'LLM may still be loading; run make health.'

health:
	$(COMPOSE) run --rm --no-deps agent python -m tools.health

seed: env
	$(COMPOSE) up -d --wait postgres
	$(COMPOSE) run --rm --no-deps agent python -m tools.bootstrap

test: env
	$(COMPOSE) build agent tools
	$(COMPOSE) up -d --wait postgres jaeger
	$(COMPOSE) run --rm --no-deps agent python -m tools.bootstrap
	$(COMPOSE) up -d --wait tools
	$(COMPOSE) run --rm --no-deps -e TRACE_ENABLED=0 -e RUN_INTEGRATION_TESTS=1 agent python -m tools.run_tests

eval:
	$(COMPOSE) run --rm --no-deps agent python -m tools.evaluate --config $(CONFIG) --suite $(SUITE) --repeats $(REPEATS)

load: switch
	$(COMPOSE) run --rm --no-deps agent python -m tools.load --url http://agent:8000 --config $(CONFIG) --concurrency $(CONCURRENCY) --requests 30 --warmup 3

switch:
	$(COMPOSE) up -d --wait --force-recreate agent

traces:
	$(COMPOSE) run --rm --no-deps agent python -m tools.trace_demo --config $(CONFIG)

demo:
	python -m tools.demo_release

down:
	$(COMPOSE) down

clean:
	@echo 'WARNING: deletes this Compose project volumes, including PostgreSQL, embeddings, model cache and saved dialogs.'
	$(COMPOSE) down -v --remove-orphans

lock:
	$(COMPOSE) run --rm --no-deps agent pip freeze > requirements-resolved.txt
