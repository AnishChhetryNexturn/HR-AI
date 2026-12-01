# Project: HR-AI (conversational HR assistant)

## Stack
Python 3.11+, LangGraph, LangChain-core (models/tools only), FastAPI, Pydantic v2,
pydantic-settings, PostgreSQL 16 + pgvector, pytest, ruff, mypy, import-linter.
Postgres adapters (pgvector retriever, PostgreSQL auditor/checkpointer) are opt-in
through `database.mode=postgres`; memory mode is the offline default.

## Architecture rules (non-negotiable)
1. Hexagonal architecture: domain -> application -> infrastructure. Dependencies point inward only.
2. `domain/` is pure Python. It must NOT import langgraph, langchain, fastapi, psycopg, or any vendor SDK.
3. `application/` imports `domain/` only, never `infrastructure/`.
4. Only `container.py` may reference concrete adapter classes.
5. Every external dependency (LLM, HRMS, DB, vector store, auth, tracing) is a `typing.Protocol` port in `domain/ports/` with swappable adapters in `infrastructure/`.
6. NO hard-coded business values: model names, thresholds, leave entitlements, editable fields, regexes, prompts, URLs, and feature flags come from `config/` (YAML) or environment variables.
7. Eligibility, LOP computation, validation, and authorisation are deterministic code. The LLM only does intent routing, tool selection, and phrasing results.
8. Employee identity comes from the verified auth context, never from LLM output. Tool schemas must NOT contain `employee_id`; inject it from state.
9. The LLM never writes to the HRMS. Writes go through a validator, a human confirmation (LangGraph `interrupt`), then the repository, then an audit event.
10. Policy answers must come only from retrieved policy chunks, with mandatory citations. If retrieval confidence is below threshold, refuse without calling the LLM.
11. Each HR feature is a self-contained plugin under `application/features/<name>/` with a manifest. Adding a feature must not require editing the core graph.

## Code standards
- Full type hints, mypy strict on `domain/`. Pydantic models for all data crossing boundaries.
- Small functions, docstrings on public APIs, no global state, no print statements (use structured logging).
- Never put secrets in code or config files.
- Every new port needs: a Protocol, a mock adapter, and a contract test suite.
- Every new feature needs: unit tests (no LLM), a graph test (fake LLM), and at least one eval case.