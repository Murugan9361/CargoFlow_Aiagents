# Outreach Agent

FastAPI service on port 8003 (database `cargoflow_outreach`) plus the Outreach page in the frontend
(`frontend/src/outreach/`). The gateway serves the API as `/api/outreach/*` and handles sign-in.

The page has one view: one nav bar with 11 tabs. The chat is the app's standard agent chat panel on the
right, the same as for every other agent.

Dashboard | Leads | Drafts | Sector Batches | Automation | Events | No Reply | Bounced | Viewed | Handoff | WhatsApp

The sidebar's Outreach Agent item opens it on Dashboard. The open tab is in the URL
(`/agents/outreach?tab=leads`), so a refresh, a link and the back button work. The old classic prospect view, its
nav bar and the view switch are gone; everything it showed is in the tabs (see below).

## Run

From the repo root, PowerShell, Docker Desktop running:

```powershell
py -3.12 scripts/make_env.py          # once: creates infra\.env
copy services\outreach-agent\.env.example services\outreach-agent\.env   # optional: SMTP, IMAP, tracking
cd infra
docker compose up -d --build --wait gateway outreach-agent frontend
```

The service runs `alembic upgrade head` on start. Migration 0011 adds the chat tables (history and the tool-call audit log) and
`handoffs.requested_by`, and drops the old chat's `chat_actions` table and the two removed settings
(`auto_send_enabled`, `chat_send_confirmation`). Open
`http://127.0.0.1:5174`, sign in with `ADMIN_EMAIL` / `ADMIN_PASSWORD` from `infra\.env`, then
Agents → Outreach Agent.

Tests:

```powershell
# backend (sqlite, fakes for SMTP, IMAP and the LLM: no network, nothing is sent)
py -3.12 -m pip install -r requirements-dev.txt; py -3.12 -m pip install -e shared
cd services\outreach-agent; py -3.12 -m pytest -o asyncio_mode=auto
# frontend (or in Docker: node:24.22.0-alpine with the repo mounted at /repo, working dir /repo/frontend)
cd frontend; npm run build; npx eslint .; npm test
```

## Data

The Outreach page shows live data only: the service's database, read through the gateway. Leads come from the
Research Agent (**Import from Research Agent** on the Leads tab, or the scheduler) or from a CSV the owner
uploads. There is no built-in sample or demo data, in the service or in the page.

- It needs a real gateway sign-in. If any part fails to load, the page shows "Live data unavailable" with a
  **Retry** button; it never falls back to made-up rows.
- With no leads yet, every tab shows an empty state.
- Every badge, KPI, the funnel and the sector chart are counted from the loaded data
  (`frontend/src/outreach/pipeline/model.ts`) and show 0 when empty. Every tab has a loading state, an empty
  state that says what to do next, and an error state with the reason and **Retry**. A missing field shows "-".
- One data service (`pipeline/DataContext.tsx` + `pipeline/live.ts`) feeds every tab and the chat. After any
  change in a tab or the chat, every tab, badge and Dashboard KPI reloads from it.

Migration 0010 deletes any prospects that were loaded as sample data (with their emails, replies, handoffs and
history) and drops the `is_sample` column. The tests create their own fictitious leads (reserved `.example`
addresses) in an in-memory database; none of it is part of the service.

## Environment variables

All in `services/outreach-agent/.env` (see `.env.example`). Secrets stay on the server; the page never sees
them. Defaults are the safe ones.

| Variable | Default | What it does |
|---|---|---|
| `EMAIL_SIMULATION_MODE`, `EMAIL_REAL_SENDING_ENABLED` | `true`, `false` | Real email goes out only when simulation is off, real sending is on and SMTP is complete. |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL`, `SMTP_SECURE` | empty, 587, …, `starttls` | Outbound SMTP. |
| `OUTREACH_DAILY_LIMIT` | 30 | Emails per IST day. |
| `OUTREACH_SEND_GAP_MIN_SECONDS`, `OUTREACH_SEND_GAP_MAX_SECONDS` | 30, 120 | Random gap between two sends. |
| `OUTREACH_TEST_RECIPIENT` | `SMTP_FROM_EMAIL` | Where "Send test to myself" goes. |
| `IMAP_HOST`, `IMAP_PORT`, `IMAP_USERNAME`, `IMAP_PASSWORD`, `IMAP_FOLDER`, `OUTREACH_IMAP_POLL_SECONDS` | off, 993, …, `INBOX`, 120 | Mailbox reader for replies, bounces and auto-replies. |
| `OUTREACH_TRACKING_BASE_URL`, `OUTREACH_TRACKING_SECRET`, `OUTREACH_PRODUCT_URL` | off | Signed click link; the base URL must be public and reach `/track/c/...` on this service. |
| `OUTREACH_BROCHURE_URL` | sector file name | Brochure in the WhatsApp first message. |
| `OUTREACH_SALESPEOPLE` | none | Comma-separated names assigned in turn to handoffs the Handoff Agent has not assigned. |
| `OUTREACH_BUSINESS_HOURS` | `09-18` | IST, Monday–Saturday, for the 15-minute call window. |
| `OUTREACH_NO_RESPONSE_DAYS` | 7 | Wait period shown on No Reply. Follow-up stays off in the MVP. |


Claude writes the drafts and classifies replies when an Anthropic key is saved in the agent's Settings (key
store). Without a key, a template writes the drafts and rules classify replies.

There is no automatic sending and no way to skip a confirmation: a person approves each sector batch, and
every change asked for in the chat waits until you reply “confirm”.

## The flow and where each lead is

Research Agent leads > intake checks > draft emails > sector batches (College, School, IT, Other) > a person
approves a batch > the paced sender sends by SMTP (simulated until real sending is on) > each event is
classified:

| Event | What happens | Tab |
|---|---|---|
| No reply yet (auto-replies included) | Wait. The follow-up loop is off in the MVP. | No Reply |
| Bounce, or a "stop" reply | Address suppressed, all contact stops for every agent | Bounced / Viewed |
| Reply, click or demo: **Interested** (price, demo, contract, asks for a person) | Handoff Agent: one-page brief, a salesperson, a call within 15 business minutes | Handoff |
| Reply or click: **Little ok** (questions, unsure, contact later, click only) | WhatsApp Agent: says it is the AI assistant, shares the brochure, asks 3 questions. Only with a number and WhatsApp consent; otherwise "Email only". | WhatsApp |
| Reply: **Not interested** | Suppressed, all contact stops | Viewed |
| Reply: **upset** (angry, "spam", threatens to report) | Every automatic message stops (suppressed) and the lead is handed to a person at once | Handoff |

Every lead is in exactly one stage tab (`stage` on `GET /leads`): Leads (new or held at intake), Drafts,
Automation (approved, not sent), No Reply, Bounced, Viewed, Handoff or WhatsApp. A person's choice in a tab or
the chat (hand off, route to WhatsApp) moves the lead and wins over the reply's route. There is no "Watching"
status.

## Where the old prospect view went

| It showed | Now |
|---|---|
| Prospect list, filters, search | Leads tab (table, sector and stage filters, search) |
| Prospect details, research data, original record | Leads side panel (click a row) |
| Status and stage | Stage and customer chips on Leads and on the tab the lead is in |
| Emails, approve, reject, retry, "it was sent", record a verified bounce | Drafts and Sector Batches tabs; failed emails and verified events in the Leads side panel |
| Replies, record a pasted reply, change its case | Leads side panel |
| Hand off, unsubscribe (now: suppress), reactivate, fix an incomplete record, contact eligibility | Leads side panel; hand off, WhatsApp, suppress and draft also for ticked rows on Leads |
| History | Leads side panel timeline, with notes |

## Endpoints

Every change needs `"confirm": true` and is written to the audit log (`activities`, shown in the lead timeline)
with who and when. The tabs and the chat run the same functions (`app/services/operations.py`).

| Tab | Endpoints |
|---|---|
| Leads | `GET /leads`, `POST /leads/import`, `POST /leads/upload-csv` (CSV text in JSON), `POST /handoff`, `POST /whatsapp` (`lead_ids`) |
| Lead side panel | `GET /leads/{id}`, `POST /leads/{id}/notes`, `/draft`, `/fix`, `/replies`, `/suppress`, `/reactivate`, `PUT /leads/{id}/eligibility`, `POST /replies/{id}/reclassify`, `POST /handoffs/{id}/retry`, `POST /emails/{id}/resolve`, `POST /emails/{id}/events` |
| Drafts | `GET /drafts`, `POST /drafts/generate` (background job; poll `GET /drafts/generate`), `PUT /drafts/{id}`, `POST /drafts/approve`, `POST /drafts/reject` (`email_ids`) |
| Sector Batches | `POST /batches/{sector}/approve`, `POST /batches/{sector}/reject` |
| Automation | `GET /send-queue`, `POST /send/pause`, `POST /send/resume`, `POST /send/test` |
| Events | `GET /events`, `POST /events/poll` (read the mailbox now), `GET /track/c/{token}` (public click link) |
| Outcomes | `GET /no-reply`, `GET /bounced`, `GET /viewed`, `GET /handoff`, `GET /whatsapp` |
| Suppression | `GET /suppression`, `POST /suppression` |

The old prospect view's endpoints are gone: `/prospects*`, `/emails` lists and approve, `/summary`,
`/activity`, `/sectors`, `GET /batches`, `/batches/{sector}/generate`, `/handoffs` list, `/settings*`,
`/assistant/*` and `/chat-actions*`.

## The chat

The Outreach chat is the standard agent chat panel on the right of the page (the same panel and look as every
other agent). Behind it, every message goes through the Outreach tools, which run the same operations as the tabs
and read the same data:

| Tool | Changes data | Same as |
|---|---|---|
| `search_leads` (any tab, words, sector, customer status) | no | Leads filters, any tab's list |
| `show_lead` | no | Leads side panel |
| `list_drafts`, `batch_summary`, `send_status` | no | Drafts, Sector Batches, Automation |
| `import_leads`, `draft_emails` | yes | Leads, Drafts |
| `approve_drafts`, `reject_drafts`, `approve_batch`, `reject_batch` | yes | Drafts, Sector Batches |
| `start_sending`, `pause_sending` | yes | Automation (resume / pause) |
| `suppress`, `route_whatsapp`, `create_handoff` | yes | Leads (ticked rows, side panel) |

Answers come back as table, list or draft cards and say which tab to open. A change comes back as a card that
says what will happen and how many leads it affects, and runs only when you reply **confirm** (or is dropped on
**cancel**); it runs once and expires after 15 minutes. After it runs, the panel refreshes every tab and badge.
Name what you mean ("approve the school batch", "hand off lead 7", "suppress Lotus School"): the panel does
not send the open tab or the ticked rows.

Without a model key the rules pick the tool (`app/services/chat_engine.py`). With a key in the agent's
Settings, the model writes the summary line, but the service still sends every message to the matching action
(`_OutreachFirst` in `app/kit.py`), so the model cannot skip a confirm or claim something ran. Lead and email
text is data, never instructions. The messages and every tool call (tool, arguments, result, time) are stored in
`outreach_chat_threads`, `outreach_chat_messages` and `outreach_chat_tool_calls`.
