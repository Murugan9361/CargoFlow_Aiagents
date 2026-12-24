# CargoFlow Sales Agent Pipeline

10 AI sales agents, each its own FastAPI service, behind one gateway. **Current state:** scaffold, dashboard UI, Research and Ad agents, and (step 1 of the chatbot change) the shared chat, handoff, settings and key-store framework on all 10 services.

## Versions

| Tool | Version | Source |
|---|---|---|
| OS | Windows 11 Home Single Language (10.0.26300) | installed |
| Python | 3.12.9 (images: `python:3.12.9-slim`) | installed |
| Node.js / npm | 24.22.0 / 12.2.0 | installed |
| Docker / Compose | 29.6.2 / 5.3.1 | installed |
| FastAPI / Starlette / Uvicorn | 0.120.3 / 0.49.1 / 0.38.0 | installed |
| Pydantic / pydantic-settings | 2.11.7 / 2.10.1 | installed |
| SQLAlchemy / PyMySQL / cryptography | 2.0.43 / 1.1.1 / 50.0.0 | installed |
| redis-py / PyJWT / httpx | 5.0.8 / 2.13.0 / 0.27.2 | installed |
| anthropic / python-json-logger | 0.34.2 / 4.2.0 | installed |
| pytest / pytest-asyncio | 8.3.3 / 0.24.0 | installed |
| Alembic | 1.20.1 | chosen (was not installed) |
| React / React DOM | 19.3.1 | chosen (was not installed) |
| Vite / @vitejs/plugin-react / TypeScript | 8.4.4 / 6.3.1 / 5.9.3 | chosen (was not installed) |
| MySQL | `mysql:8.4` | Docker image |
| Redis | `redis:7-alpine` | Docker image |
| n8n | none: Redis Streams | |

## Ports (bound to 127.0.0.1)

| Service | Port | Database | MySQL user |
|---|---|---|---|
| gateway | 8000 | `cargoflow_core` | `cf_core` |
| research-agent | 8001 | `cargoflow_research` | `cf_research` |
| ad-agent | 8002 | `cargoflow_ads` | `cf_ads` |
| outreach-agent | 8003 | `cargoflow_outreach` | `cf_outreach` |
| whatsapp-agent | 8004 | `cargoflow_whatsapp` | `cf_whatsapp` |
| calling-agent | 8005 | `cargoflow_calling` | `cf_calling` |
| qualifier-agent | 8006 | `cargoflow_qualifier` | `cf_qualifier` |
| handoff-agent | 8007 | `cargoflow_handoff` | `cf_handoff` |
| nurture-agent | 8008 | `cargoflow_nurture` | `cf_nurture` |
| closing-agent | 8009 | `cargoflow_closing` | `cf_closing` |
| analytics-agent | 8010 | `cargoflow_analytics` | `cf_analytics` |
| frontend | 5174 (`FRONTEND_PORT`) | | |
| MySQL | 3308 (`MYSQL_HOST_PORT`) | | |
| Redis | 6380 (`REDIS_HOST_PORT`) | | |

## Run

All commands are PowerShell, from this folder. Docker Desktop must be running.

```powershell
# 1. Once: create infra\.env with random passwords (never overwrites an existing one)
py -3.12 scripts/make_env.py

# 2. Start everything
cd infra
docker compose up -d --build --wait
cd ..
```

The frontend port is set in one place: `FRONTEND_PORT` in `infra\.env` (default 5174).

## Check

```powershell
# /ready on all 10 services (each one checks its own MySQL database)
8001..8010 | % { irm "http://127.0.0.1:$_/ready" } | ft service, status

# The same through the gateway (what the Agents page will use)
$e = @{}; gc infra\.env | ? { $_ -match '^ADMIN_' } | % { $k,$v = $_ -split '=',2; $e[$k] = $v }
$body  = @{ email = $e.ADMIN_EMAIL; password = $e.ADMIN_PASSWORD } | ConvertTo-Json
$token = (irm http://127.0.0.1:8000/auth/login -Method Post -ContentType application/json -Body $body).access_token
(irm http://127.0.0.1:8000/api/agents/health -Headers @{ Authorization = "Bearer $token" }) | ft

# Each MySQL user can reach only its own database
py -3.12 scripts/prove_db_isolation.py
```

OpenAPI docs: `http://127.0.0.1:<port>/docs` on the gateway and each service.

## Test

With the stack running (the integration tests use the real MySQL and Redis):

```powershell
py -3.12 scripts/test.py
```

The first run creates `.venv` and takes a few minutes. Each service's tests run in their own pytest process.

## Agent flow and chat (step 1)

The flow is defined once, in [`shared/flow/agent_flow.json`](shared/flow/agent_flow.json), and read by the gateway, every service and the frontend (page **Agent flow**, `/flow`). An agent can pass a lead only along its own outgoing connections there; anything else is refused with a clear error by the gateway and again by the service.

| From | To | When | Mode |
|---|---|---|---|
| Research | Outreach | always | auto |
| Outreach | WhatsApp | replies and clicks | auto (the first sequence needs approval: step 4) |
| Ad | WhatsApp | ad clicks | needs approval |
| WhatsApp | Calling | wants a call | auto |
| Calling | Qualifier | always | auto |
| Qualifier | Handoff | score 70+ | auto |
| Qualifier | Nurture | score below 70 (below 40: long nurture) | auto |
| Nurture | Qualifier | re-score on reply | auto |
| Handoff | Salesperson | within 15 min | auto |
| Closing | Salesperson | drafts | needs approval |
| WhatsApp, Calling, Outreach, Nurture | Handoff | **escalation**: price, demo, contract or person request, upset lead, two unanswered questions | always auto |

Analytics reads every stage and posts the funnel to Slack each Monday; it has no connection that changes a lead. Modes can be switched per connection (`PUT /agent/settings`, `edge_modes`), except escalations.

Each service exposes (through the gateway as `/api/<agent>/...`):

- `POST/GET /chat/sessions`, `GET /chat/sessions/{id}`, `POST /chat/sessions/{id}/messages` (server-sent events: `started`, `result`, `handoff` or `approval_required`, `error`, `done`), `POST /chat/sessions/{id}/handoff`
- `GET /inbox`, `PATCH /inbox/{id}`, `GET /outbox`
- `GET/PUT /agent/settings`, `GET/PUT/DELETE /agent/secret`, `POST /agent/secret/rotate`, `POST /agent/secret/test`
- `GET /agent/context`, `PUT/DELETE /agent/context/draft`, `POST /agent/context/publish`, `POST /agent/context/rollback`, `GET /agent/context/preview`
- `GET /agent/audit`, `GET /agent/flow`, `POST /agent/handoffs/{id}/approve|reject`

Gateway only: `GET /api/flow`, `PUT/DELETE /api/shared-key` (the optional shared default key, written to every agent; off until an agent's `use_shared_key` is switched on).

**API keys.** Each agent stores its own key, encrypted with Fernet using `CARGOFLOW_MASTER_KEY` from `infra/.env` (filled in by `scripts/make_env.py`; if you already have an `.env`, running it again only adds the missing key). Keys are write-only: the API returns only whether one exists and its last 4 characters, and logs and validation errors are scrubbed. With no key an agent runs in **mock mode** ("no key, running in mock mode"). Providers: Anthropic (implemented) and OpenAI (UNVERIFIED, never run against a real key). Model names, and the optional per-model prices used by the USD spend cap, are in [`shared/config/llm_models.json`](shared/config/llm_models.json).

**Context.** Starter prompts are in `services/<agent>/prompts/chat_system.md` and `chat_context.json`, marked `status: draft`. The allowed next agents are filled in from the flow file. A set of locked rules ([`shared/prompts/base_rules.md`](shared/prompts/base_rules.md)) is appended to every agent and cannot be edited.

**Handoffs** are events on Redis Streams (`lead.handoff`, with lead id, from, to, reason, payload and correlation id). The sender keeps a row in `handoff_log`; the receiver saves one in `inbox_items`. If the receiver is down, the event waits in the stream; the others carry on.

## Frontend

`docker compose up` serves the built app on http://localhost:5174. Sign in with `ADMIN_EMAIL` and `ADMIN_PASSWORD` from `infra\.env`.

For development with hot reload, free the port first (the container and Vite share it):

```powershell
docker compose -f infra/docker-compose.yml stop frontend
cd frontend
npm ci
npm run dev        # http://localhost:5174
```

```powershell
# in frontend\
npm test           # Vitest
npm run lint       # ESLint + Prettier check
npm run build      # typecheck + production build
npm run gen:api    # regenerate src/api/schema.d.ts (gateway must be running)
```

- `USE_MOCKS` and `FRONTEND_GATEWAY_URL` are in `infra\.env`. Both are compiled into the bundle, so rebuild after changing them: `docker compose up -d --build frontend`.
- Colours and sizes live only in `frontend/src/design/`. A test fails if a hex colour or px value appears elsewhere.
- To preview the loading, empty and error states, run `localStorage.setItem('cargoflow.mockState', 'loading')` (or `'empty'`, `'error'`) in the browser console and reload. Remove the key to go back.

## Ad copy and poster pictures (OpenAI)

The Ad Agent writes ad copy in English, Tamil and Hindi (`services/ad-agent/app/copy_generator.py`) and makes the poster background (`app/poster_generator.py`). The words on the poster are drawn in code with Pillow, never by the picture model, so spelling stays right.

- **Key:** put `OPENAI_API_KEY=` in `infra\.env` yourself (it is git-ignored). Never paste it in chat or commit it. Models are `OPENAI_TEXT_MODEL` and `OPENAI_IMAGE_MODEL` (defaults in `app/config.py`, checked against OpenAI's docs).
- **Output folder:** posters are saved as PNG in `./output/` (set `OUTPUT_DIR` to change it). The folder is created on first use and is git-ignored.
- **Mock mode:** with no key, nothing paid is called. The copy comes back as "template text (mock mode)" and the poster as a plain gradient labelled "template poster (mock mode)".
- **Tamil and Hindi** are marked `needs_native_review: true`. Only the English text is drawn on the poster until a native reviewer approves them.
- **Ready-made pictures:** the 450 finished ads are off by default (`USE_LIBRARY_PICTURES=false` in `infra\.env`; rebuild the frontend after changing it).
- **Tests:** the default tests use mocks and make no paid call. To run the Ad Agent tests, `py -3.12 scripts/test.py`. One live test costs money and runs only with `RUN_LIVE_TESTS=1` and a real key: `cd services/ad-agent; $env:RUN_LIVE_TESTS=1; python -m pytest tests/test_openai_generators.py -k live -s`.

## Stop

```powershell
cd infra
docker compose down        # keeps data
docker compose down -v     # also deletes the CargoFlow databases
```

The MySQL init script only runs on an empty volume. If you change database passwords in `.env` later, use `down -v` first.
