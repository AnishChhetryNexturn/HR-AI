# HR-AI

A loosely coupled, plugin-based conversational HR assistant scaffold. The local
runtime uses seeded HRMS data, deterministic domain services, an in-memory policy
retriever, and a scriptable fake LLM. No API keys or external accounts are needed.

## Architecture

```text
FastAPI / CLI
     |
     v
LangGraph main graph ---- auto-discovered feature subgraphs
     |                     | welcome | leave | LOP | profile | policy |
     v
Application guardrails and deterministic domain services
     |
     v
Domain ports (Protocols)
     |
     v
Container ---- Mock HRMS / Fake LLM / In-memory retrieval / auditors
     |
     +-------- Optional adapter stubs (Zoho People / PostgreSQL)
```

The domain has no web or graph framework dependencies. Infrastructure adapters
implement domain ports, while `container.py` is the composition root that maps
configuration names to concrete implementations. Employee identity is resolved
through the authenticator and injected into graph state; feature tool schemas do
not accept an employee identifier.

## Repository map

| Location | What belongs there |
| --- | --- |
| `.github/copilot-instructions.md` | Architecture and contributor rules |
| `.github/workflows/ci.yml` | Automated lint, type, boundary, and test checks |
| `config/` | Adapter selections, feature flags, policies, intent examples, and prompts |
| `data/policies/` | Source Markdown used by policy retrieval |
| `src/hr_ai/domain/entities/` | Pydantic HR domain records |
| `src/hr_ai/domain/ports/` | Protocols that infrastructure adapters implement |
| `src/hr_ai/domain/rules/` and `services/` | Deterministic business rules and services |
| `src/hr_ai/application/graph/` | Shared LangGraph state and graph assembly |
| `src/hr_ai/application/features/<name>/` | A feature's manifest, graph, tools, and schemas |
| `src/hr_ai/application/guardrails/` | Grounding, refusal, and PII checks |
| `src/hr_ai/infrastructure/` | Mock or external-system adapter implementations |
| `src/hr_ai/interfaces/api/` and `cli/` | HTTP and command-line interfaces |
| `src/hr_ai/container.py` | Adapter selection and dependency wiring |
| `scripts/` | Local seed-data and policy-ingestion utilities |
| `tests/unit/`, `contract/`, `graph/`, `evals/` | Unit, port, workflow, and behavior tests |
| `Dockerfile`, `docker-compose.yml` | Local API and PostgreSQL development setup |

Put a new Python module beside the code it extends. For example, add a domain
Protocol under `src/hr_ai/domain/ports/`, its adapter under
`src/hr_ai/infrastructure/`, and contract coverage under `tests/contract/`.
Add policy text under `data/policies/` and configuration or prompt templates
under `config/`; do not put secrets in either location.

## Publishing and collaborating

The project owner can authenticate with GitHub CLI, set the commit identity,
review the staged project files, and publish the initial `main` branch with:

```powershell
gh auth login --hostname github.com --git-protocol https --web
git config user.name "Your Name"
git config user.email "YOUR_GITHUB_NOREPLY_EMAIL"
git status --short
git add -A
git diff --cached --check
git commit -m "Initial HR-AI project scaffold"
git push -u origin main
```

Replace the name and email with the identity you want on commits. If GitHub CLI
isn't installed, Git for Windows' credential manager can authenticate when you
run `git push`. `.gitignore` excludes local environments, credentials, caches,
and build output; never force-add `.env` or generated cache folders.

Pushing the repository does not change its visibility or grant access. To give
teammates access, the repository owner should invite them under the repository's
**Settings → Collaborators and teams** page (or add the appropriate organization
team). They can clone after accepting the invitation.

Collaborators can clone the repository after the initial push:

```powershell
git clone https://github.com/AnishChhetryNexturn/HR-AI.git
cd HR-AI
git switch -c feature/short-description
```

For each change, add files in the locations above, run the relevant checks,
then publish a branch and open a pull request:

```powershell
git add path\to\changed-file.py
git status --short
py -3.11 -m pytest
git commit -m "Describe the change"
git push -u origin feature/short-description
```

After teammates merge work, update a local `main` with `git switch main` and
`git pull origin main`, then create another feature branch. Avoid committing
directly to `main` for routine changes.

## Team work split and integration contract

To keep graph and API work independent:

| Owner | Primary files |
| --- | --- |
| LangGraph owner | `src/hr_ai/application/graph/`, `src/hr_ai/application/registry.py`, `src/hr_ai/application/features/`, `src/hr_ai/application/guardrails/`, and `tests/graph/` graph cases plus `tests/evals/` |
| API owner | `src/hr_ai/interfaces/api/` and `tests/graph/test_api.py` |
| Coordinate before changing | `src/hr_ai/application/graph/state.py`, `src/hr_ai/application/runtime.py`, `src/hr_ai/container.py`, and domain ports |

The API authenticates the request and supplies the trusted employee identity to
the graph; the HTTP body must not choose an `employee_id`. A normal API turn has
`thread_id` and `message`; a resumed turn has the same `thread_id` and a
`resume_payload`. The graph invocation contract is:

```python
graph.invoke(
    {"employee_id": authenticated_employee_id, "message": message},
    {"configurable": {"thread_id": thread_id}},
)
```

The graph state is defined in
`src/hr_ai/application/graph/state.py`. The API returns the graph's `intent`,
`response`, and optional `citations`. Profile changes pause with an interrupt;
the API reads pending interrupt values from `graph.get_state(config).tasks`,
returns them to the client for confirmation, then resumes the same `thread_id`
using `Command(resume=resume_payload)`. The graph validates the change, writes
only after confirmation, and records the audit event. Keep this contract stable;
discuss any state or response shape change with both owners before merging.
The checkpoint retains prior turns; each new turn clears transient response and
citation fields, while the router receives the most recent
`conversation_history_limit` messages for follow-up routing.

## Quickstart

Requires Python 3.11 or newer.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
make install
make test
make run
```

If GNU Make is not available on Windows, the equivalent commands are
`py -3.11 -m pip install -e ".[dev]"`, `py -3.11 -m pytest`, and
`py -3.11 -m uvicorn hr_ai.interfaces.api.main:app --reload --app-dir src`.

The API is available at `http://127.0.0.1:8000`; `GET /health` checks liveness
and `POST /chat` accepts a `thread_id` and `message`. The default mock
authenticator uses employee `E1001`. Run `hr-ai-chat` (or
`python -m hr_ai.interfaces.cli.chat`) for an interactive local session. The
profile update flow pauses for confirmation before writing the mock HRMS and
recording an audit event.

Set `HR_AI_FAKE_LLM_SCRIPT` to a JSON object of role-to-response strings to script
local model responses. `HR_AI_CONFIG_DIR` selects another configuration folder;
database URL, environment, logging level, and the JWT secret are supplied through
environment variables.

## Common commands

| Command | Purpose |
| --- | --- |
| `make install` | Install pinned runtime and development dependencies |
| `make lint` | Run Ruff lint and formatting checks |
| `make typecheck` | Run mypy |
| `make imports` | Verify import-layer contracts |
| `make test` | Run unit, contract, graph, and evaluation tests |
| `make run` | Start the local FastAPI server |
| `make up` / `make down` | Start/stop API and pgvector PostgreSQL with Compose |
| `make ingest` | Validate policy documents for local retrieval |

## Configuration and adapter selection

`config/app.yaml` selects an adapter for each port. For example, change
`adapters.employee_repo` from `mock` to `zoho_people` to select the Zoho stub.
The stub raises a clear `NotImplementedError` when first used; no credentials
or Zoho account are required. The same selection pattern applies to other HRMS
ports. `config/app.local.yaml` is a small local override example. Model-role
names, retrieval thresholds, feature flags, field policy, intent examples,
leave rules, and prompt templates are externalized under `config/`.

## Add an adapter

1. Implement the existing Protocol in `src/hr_ai/domain/ports/`.
2. Add an adapter under `src/hr_ai/infrastructure/` and test the same contract
   exercised by the mock adapter.
3. Register the adapter name in the matching factory map in `container.py`.
4. Select it in `config/app.yaml`. Do not add adapter imports to the domain or
   application layers.

## Add a feature plugin

Create a package under `src/hr_ai/application/features/<feature_name>/` with
`manifest.py`, `graph.py`, `tools.py`, `schemas.py`, and `__init__.py`.
Export a `FeatureManifest` named `MANIFEST` from `manifest.py`, and implement
`build_graph(services)` in `graph.py`. The registry discovers feature packages
automatically, mounts enabled graphs by manifest intent, and does not require
editing the core graph. Bind employee identity from `GraphState`, never from a
tool argument, and add feature unit, graph, and evaluation tests.

## Deferred integrations

The Zoho People and PostgreSQL auditor/checkpointer/retriever implementations
are explicit scaffolding stubs. The local default does not connect to them.
Policy QA runs as a dedicated subgraph: retrieve, relevance gate, constrained
generation, verifier, exact source-citation check, then answer or refusal.
Low-confidence retrieval refuses before answer generation or verifier calls.
