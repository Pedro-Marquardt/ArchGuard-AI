# Atalhos Docker — sempre em background (-d); logs via scripts/docker-logs.sh
export DOCKER_BUILDKIT ?= 1
export COMPOSE_DOCKER_CLI_BUILD ?= 1

.PHONY: build build-legacy up up-dev up-build up-legacy down ps logs logs-app logs-chroma

build:
	./scripts/docker-build.sh

build-legacy:
	./scripts/docker-build.sh legacy

up:
	./scripts/docker-up.sh

up-dev:
	./scripts/docker-up.sh

up-build:
	./scripts/docker-up.sh --build

up-legacy:
	COMPOSE_FILE= ./scripts/docker-up.sh

down:
	./scripts/docker-down.sh

ps:
	@bash -c 'source scripts/lib/compose.sh && archguard_compose ps'

logs:
	./scripts/docker-logs.sh

logs-app:
	./scripts/docker-logs.sh app

logs-chroma:
	./scripts/docker-logs.sh chromadb
