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
     |                     | welcome | leave | attendance | profile | policy |
     v
Application guardrails and deterministic domain services
     |
     v
Domain ports (Protocols)
     |
     v
Container ---- HRMS / LLM / Employee policy store / auditors
     |
     +-------- Zoho People OAuth/HR adapters / PostgreSQL adapters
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
| `src/hr_ai/domain/entities/` | Pydantic HR domain records |
| `src/hr_ai/domain/ports/` | Protocols that infrastructure adapters implement |
| `src/hr_ai/domain/rules/` and `services/` | Deterministic business rules and services |
| `src/hr_ai/application/graph/` | Shared LangGraph state and graph assembly |
| `src/hr_ai/application/features/<name>/` | A feature's manifest, graph, tools, and schemas |
| `src/hr_ai/application/guardrails/` | Grounding, refusal, and PII checks |
| `src/hr_ai/infrastructure/` | Mock or external-system adapter implementations |
| `src/hr_ai/interfaces/api/` and `cli/` | HTTP and command-line interfaces |
| `src/hr_ai/container.py` | Adapter selection and dependency wiring |
| `scripts/` | Local database and seed-data utilities |
| `tests/unit/`, `contract/`, `graph/`, `evals/` | Unit, port, workflow, and behavior tests |
| `Dockerfile`, `docker-compose.yml` | Local API and PostgreSQL development setup |

Put a new Python module beside the code it extends. For example, add a domain
Protocol under `src/hr_ai/domain/ports/`, its adapter under
`src/hr_ai/infrastructure/`, and contract coverage under `tests/contract/`.
Import policy documents from Zoho People. Add configuration or prompt templates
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

Requires Python 3.11 or newer; Python 3.12 is recommended on Windows.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
Copy-Item .env.example .env
python -m pip install -e ".[dev]"
python -m pytest
python -m uvicorn hr_ai.interfaces.api.main:app --reload --app-dir src
```

The web app and API are available at `http://localhost:8000`; open the root URL
for the employee dashboard and chat UI, or `/docs` for interactive API docs.
The test command in the Quickstart assumes the mock test configuration described
under [Running tests](#running-tests). If local configuration selects Zoho
adapters, use those test overrides instead.
For the two-port local setup, run `python scripts/run_local.py` from the
repository root. Open `http://localhost:3000`. The same server receives the
Zoho callback at `http://localhost:8000/auth/zoho/callback` so the login state
and session are shared between both ports. Register that exact callback URL with
Zoho and use `localhost` consistently for the browser and callback host.
`GET /health` checks liveness and `POST /chat` accepts a `thread_id` and
`message`. The default mock
authenticator uses employee `E1001`. Run `hr-ai-chat` (or
`python -m hr_ai.interfaces.cli.chat`) for an interactive local session. The
chat responds to greetings and capability questions with the HR services enabled
in the current configuration.
profile, leave, and attendance actions pause for confirmation before writing
to the configured HRMS adapter.

The default provider is a fake model for an offline demo. To use Ollama, install
it, run `ollama pull gemma3:1b`, and set `HR_AI_LLM_PROVIDER=ollama` in `.env`.
To use Gemini, set `HR_AI_LLM_PROVIDER=gemini` and `HR_AI_GEMINI_API_KEY` in
`.env`; the default model for each role is `gemini-3.5-flash-lite`. Model IDs can be
overridden per role with `HR_AI_ROUTER_GEMINI_MODEL`,
`HR_AI_ANSWER_GEMINI_MODEL`, and `HR_AI_VERIFIER_GEMINI_MODEL`. Keep API keys
private. Gemini prompts are sent to Google's API; use it with HR data only when
approved by your organization. `HR_AI_FAKE_LLM_SCRIPT` can script fake responses.
Configuration values such as the database URL, environment, logging level,
provider, and secrets are read from `.env` or environment variables.

## Demo API endpoints

The app exposes authenticated HR resources:

| Endpoint | Purpose |
| --- | --- |
| `GET /health` | Liveness check |
| `GET /ready` | Readiness check |
| `GET /auth/status` | Sign-in and feature status |
| `GET /auth/login` | Start Zoho Accounts sign-in when enabled |
| `POST /auth/logout` | End the current browser session |
| `GET /me` or `GET /profile` | Authenticated employee profile |
| `GET /leave/balances` | Configured leave balances |
| `GET /leave/balance/{leave_type}` | One leave balance |
| `GET /leave/requests` | Leave requests |
| `GET /leave/requests/{request_id}` | Refresh one employee-owned leave request's status |
| `POST /leave/requests/preview` | Preview full/half-day dates, calendar adjustments, and balance |
| `POST /leave/requests` | Submit a previewed, explicitly confirmed leave request |
| `GET /attendance` | Attendance summary |
| `GET /attendance/today` | Today's attendance punches |
| `POST /chat` | HR conversation or confirmation of a leave, attendance, or profile action |

Interactive API documentation is available at `http://localhost:8000/docs`.
Set `HR_AI_CORS_ORIGINS` to a comma-separated list of browser origins when a
separate demo frontend calls the API.

The leave page and chat assistant let employees request individual full- or half-day dates and
select first- or second-half sessions. The preview shows the selected dates and
current balance. Zoho People determines eligibility, notice, quotas, overlaps, and
calendar rules at submission. Confirmed requests are read back to verify their
saved dates and half-day sessions. When Zoho rejects a request, the assistant
uses the provider error to explain the rejection.

## Common commands

| Command | Purpose |
| --- | --- |
| `make install` | Install pinned runtime and development dependencies |
| `make format` | Apply Ruff lint fixes and formatting across source, tests, and scripts |
| `pre-commit install` | Install the commit hook that auto-fixes staged Python files |
| `make lint` | Run Ruff lint and formatting checks |
| `make typecheck` | Run mypy |
| `make imports` | Verify import-layer contracts |
| `make test` | Run unit, contract, graph, and evaluation tests |
| `make run` | Start the local FastAPI server |
| `make up` / `make down` | Start/stop API and pgvector PostgreSQL with Compose |

After `make install`, run `pre-commit install` once in every clone. Before
committing, the hook applies Ruff lint fixes and formatting to staged Python
files and stages those fixes with the commit. If a change bypasses the hook or
was created before the hook was installed, run `make format` and then `make
lint`. CI deliberately checks formatting rather than silently rewriting files,
so run `make lint` locally before pushing.

## Measuring chat latency

Set `HR_AI_LOGGING__LATENCY=true` in `.env` and restart the server. At `INFO`
log level, each `POST /chat` gets a random request ID shared by its timing lines.
Compare `chat.total`, authentication, checkpoint reads, and the workflow. The
workflow includes any Gemini or Ollama calls (labeled by role) and Zoho API
calls. Authentication can include token loading and a Zoho refresh. These
durations overlap, so don't add parent and child stages together.

Timing lines omit prompts, employee and thread IDs, tokens, and API URLs.
They measure server time for the chat response, excluding browser rendering and
dashboard refresh requests. Set the flag to `false` to disable the timing logs.

## Running tests

The automated suite uses mock HR repositories, mock authentication, in-memory
services, and a fake LLM. It is not a live Zoho integration test. Local
`.env` or `config/app.local.yaml` settings can override the default adapters;
when that happens, set the following overrides in PowerShell from the project
root, then run the suite:

```powershell
$env:HR_AI_LLM_PROVIDER = "fake"
$env:HR_AI_ADAPTERS__EMPLOYEE_REPO = "mock"
$env:HR_AI_ADAPTERS__LEAVE_REPO = "mock"
$env:HR_AI_ADAPTERS__ATTENDANCE_REPO = "mock"
$env:HR_AI_ADAPTERS__POLICY_RETRIEVER = "in_memory"
$env:HR_AI_ADAPTERS__AUDITOR = "memory"
$env:HR_AI_ADAPTERS__ORG_GRAPH = "mock"
$env:HR_AI_ADAPTERS__AUTH = "mock"
$env:HR_AI_ADAPTERS__CHECKPOINTER = "memory"

.\.venv\Scripts\python.exe -m pytest
```

These environment overrides apply only to the current terminal; close it to
clear them. Run the full automated suite with mocks, not against a production
Zoho account. To validate Zoho credentials or live behavior, run the app with
Zoho configured and sign in using a sandbox/test account. The test suite is not
designed to safely exercise live Zoho writes.

## Configuration and adapter selection

`config/app.yaml` selects an adapter for each port. The safe default uses mock
authentication, mock HR data, and the fake LLM. To connect a Zoho People
organization for local testing:

1. Register a Zoho OAuth client in the appropriate Zoho data center and add
   the exact redirect URI you will use. For the default local setup, use
   `http://localhost:8000/auth/zoho/callback`.
2. Edit the untracked `.env` file: replace its `HR_AI_AUTH_MODE=mock` entry and
   add the Zoho client ID and secret:

   ```dotenv
   HR_AI_AUTH_MODE=zoho_accounts
   HR_AI_HOME_URL=http://localhost:3000
   HR_AI_ZOHO_REDIRECT_URI=http://localhost:8000/auth/zoho/callback
   HR_AI_ZOHO_CLIENT_ID=your-client-id
   HR_AI_ZOHO_CLIENT_SECRET=your-client-secret
   HR_AI_ADAPTERS__EMPLOYEE_REPO=zoho_people
   HR_AI_ADAPTERS__LEAVE_REPO=zoho_people
   HR_AI_ADAPTERS__ATTENDANCE_REPO=zoho_people
   HR_AI_ORG_TIMEZONE=Asia/Kolkata
   ```

   If you use `127.0.0.1`, replace `localhost` in both the redirect URI and
   browser URL. Keep the Zoho Accounts and People URLs aligned with your Zoho
   data center; the defaults in `config/app.yaml` are for Zoho India.

3. Check `zoho.employee_fields`, `zoho.profile_update_fields`,
   `zoho.leave_type_names`, and `zoho.attendance` in `config/app.yaml` against
   the field names, leave names, attendance statuses, and organization timezone
   used by your Zoho People organization. The default OAuth scopes include
   `ZOHOPEOPLE.files.ALL`, which Zoho documents for Files API listing and
   downloads, as well as scopes for employee profile updates, leave reads and
   creation, and attendance reads and regularization. If you set
   `HR_AI_ZOHO_SCOPES`, include all scopes required by the enabled features.
   Files access requires the full `files.ALL` scope documented by Zoho; verify
   this permission is acceptable for your organization before authorizing.
   Do not guess leave-type mappings.
   A leave rule with `entitlement_days: null` trusts Zoho's available balance
   as the request limit instead of applying a separate local entitlement cap.
4. Run `python scripts/run_local.py` and open `http://localhost:3000`. Employees sign in through
   their own Zoho Accounts. The Attendance page displays today's punches and the
   attendance summary. Use Regularization to correct missed punches.
   Conversational leave requests show selected dates and balance before
   requiring confirmation. Do not paste credentials or employee data into chat.

With `HR_AI_DATABASE_MODE=postgres`, Zoho sign-in stores encrypted access and
refresh tokens in the `zoho_oauth_sessions` table. Set
`HR_AI_ZOHO_TOKEN_ENCRYPTION_KEY` to a Fernet key and keep the same key across
restarts and app instances. Generate a key locally with
`python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`.
Keep the key in your environment or secret manager. Changing it requires users
to sign in again.

Existing browser sessions remain valid across restarts until their configured
expiry (eight hours by default) or logout. Logout deletes the current session
row. Expired rows cannot authenticate and are deleted on subsequent sign-ins
or when their session credential is presented. Memory mode stores sessions in
process memory, so users sign in again after a restart.
Profile updates, leave requests, and attendance regularization require explicit
confirmation before writes to Zoho.

Never commit `.env` or paste credentials into chat. `.env.example` contains
placeholders and safe local defaults; copy it to `.env` and keep real OAuth
credentials only in that untracked file or in environment variables.

Set `HR_AI_LLM_PROVIDER` to `fake`, `ollama`, or `gemini` to select a provider.
The `LLMProvider` protocol is the extension point for other model providers:
implement `generate(role, prompt)`, add the provider factory in
`src/hr_ai/container.py`, and configure its per-role model IDs in `config/app.yaml`.
`config/app.local.yaml` is a local configuration override example. Model-role
names, retrieval thresholds, feature flags, field policy, intent examples, leave
rules, and prompt templates are externalized under `config/`.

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

## Database modes

The default `database.mode: memory` uses the memory auditor
and MemorySaver checkpointer. It requires no Postgres or network services.

For local Docker Postgres:

```powershell
docker compose up -d postgres
$env:HR_AI_DATABASE_MODE = "postgres"
$env:HR_AI_DATABASE_URL = "postgresql://hr_ai:hr_ai@localhost:5432/hr_ai"
py -3.12 scripts/init_db.py
```

For hosted Postgres, set `HR_AI_DATABASE_URL` to a pgvector-enabled Postgres 16
connection string. Non-local URLs are configured with `sslmode=require`; the app
does not disable certificate checks. Run the init script once before
starting the API.

The PostgreSQL auditor and LangGraph Postgres
checkpointer are used only when `database.mode=postgres`. Memory mode remains
offline and clears conversation history on process restart.

## Policy document sync

The **Policy files** section lists all Zoho organization files, including
unsupported formats. Select individual readable files,
then use **Sync selected** to import only those choices. PDF, DOCX, Markdown,
and plain-text files are supported; legacy `.doc` files and other formats are
shown but cannot be indexed. The page reports the names and count of files whose
text was successfully extracted and indexed. You can also list files through
`GET /policies/documents`. Syncing requires `POST /policies/sync` with explicit
`{"confirmed": true}` and an authenticated employee; an optional `document_ids`
list limits the sync to selected files. The API includes category metadata, but
categories do not filter which files are listed or synced. Mock mode has an empty file catalog.
Zoho mode uses the
Zoho People Files API `GET /people/api/files/getAllFiles` and
`GET /people/api/files/downloadFile?fileId=...`, using the signed-in employee
token. The Zoho OAuth grant must include `ZOHOPEOPLE.files.ALL`; restart the
app and sign in again after adding this scope so Zoho can issue a token with
Files access. A 401 can indicate an expired token or a missing API scope, so
verify the granted scopes if signing in again does not resolve it. The
document ID, name, date, and category map to `fileID`, `fileName`, `fileDate`,
and `fileCatName` from `response.result`. Syncing always pauses for confirmation
in chat and only indexes policy text or records an audit event after approval.
Imported passages are stored in a per-employee SQLite database outside the
repository, so they remain available after an app restart. Policy answers use only
imported passages from files in the signed-in employee’s current Zoho catalog.
On Windows the default path is
`%LOCALAPPDATA%\HR-AI\policy_documents.sqlite3`; on other systems it uses the
platform's user data directory. The database is not application-encrypted;
protect the service account and its backups with your organization's storage
controls. This local store is for a single-host deployment.
