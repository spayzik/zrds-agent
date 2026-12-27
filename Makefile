ifneq ($(ZRDS_CLOUD),)
export COMPOSE_FILE=compose.yaml:compose.cloud.yaml
endif
init:
	@test -f .env || (umask 077; python3 -c 'import secrets; print("PG_PASSWORD="+secrets.token_hex(24))' > .env)
build: init
	docker compose build api
up: build
	docker compose run --rm migrate
	docker compose up -d api worker
import:
	docker compose exec worker python -m app.worker import fixture
demo: up import
	docker compose exec worker python -m app.worker wait
backup:
	docker compose exec -T db pg_dump -Fc -U zrds zrds > ../zrds.dump
