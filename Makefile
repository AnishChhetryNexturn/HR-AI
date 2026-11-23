.PHONY: install lint typecheck imports test run up down ingest

install:
	python -m pip install -e ".[dev]"

lint:
	ruff check src tests scripts
	ruff format --check src tests scripts

typecheck:
	mypy src

imports:
	lint-imports

test:
	pytest

run:
	uvicorn hr_ai.interfaces.api.main:app --reload --app-dir src

up:
	docker compose up --build

down:
	docker compose down

ingest:
	python scripts/ingest_policies.py
