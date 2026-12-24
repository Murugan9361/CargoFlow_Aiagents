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

The Outreach page shows live data only: the service's database, read through the gateway. **Leads come from the
Research Agent and from nowhere else.** The Research Agent sends a hand-off event for each lead it submitted; the
service checks it (`app/services/origin.py`) and only then creates the lead. There is no import button, no CSV
upload, no "add lead" form, no create-lead endpoint and no built-in sample or demo data, in the service or in the
page.

An event is accepted only when it carries the Research run id, the evidence for the contact, an idempotency
key and the Research origin. A hand-off that is missing one of these, or that arrives from any other source,
is refused: the reason is logged, shown in Events as "Refused", and no lead is created. The same event twice
creates one lead. Each lead shows where it came from ("From Research run 73, approved by owner on 23 Dec").
On start the service checks that every lead has a Research origin and refuses to start if one does not
(`OUTREACH_ENFORCE_ORIGIN`, on by default).

- It needs a real gateway sign-in. If any part fails to load, the page shows "Live data unavailable" with a
  **Retry** button; it never falls back to made-up rows.
- With no leads yet, every tab shows an empty state.
- Every badge, KPI, the funnel and the sector chart are counted from the loaded data
  (`frontend/src/outreach/pipeline/model.ts`) and show 0 when empty. Every tab has a loading state, an empty
  state that says what to do next, and an error state with the reason and **Retry**. A missing field shows "-".
- One data service (`pipeline/DataContext.tsx` + `pipeline/live.ts`) feeds every tab and the chat. After any
  change in a tab or the chat, every tab, badge and Dashboard KPI reloads from it.

Migration 0010 deleted prospects that were loaded as sample data and dropped the `is_sample` column. Migration
0012 adds `prospects.research_origin` (the hand-off that created the lead) and switches the model provider to
OpenRouter. Migration 0013 removes leads that have no Research origin, but only with a backup file, the Research
ledger and an explicit `GO` (see "Cleaning out leads that did not come from Research" below); when no such lead
exists it does nothing. The tests create their own fictitious leads in an in-memory database; none of it is
part of the service.

## Submissions: Research submits, a person approves here

The Research Agent submits its Verified rows to this service as soon as a run finishes. **A submission is not an
approval.** Each lead is stored with `approval_status = pending_approval` (plus `submitted_by`, `submitted_at`,
`research_run_id` and `run_title`, e.g. "Hospitals in Madurai"). Nothing is drafted, scheduled, re-engaged, routed
(Handoff, WhatsApp) or sent for a lead that is not `approved`: the check is in `contact_blockers`, in every draft path
(`draft_candidates`, `process_pending`, Draft all, a single draft, the scheduler's follow-ups and re-engagement) and in
`handoffs.queue`. A lead a person approved inside Research (the older event with `approved_by` and `approved_at`) and
every lead that existed before migration 0014 are `approved` and behave exactly as before.

| Endpoint | What it does |
|---|---|
| `GET /submissions` | `{"submissions": [...]}`, one per Research run, newest first: counts (`total`, `awaiting`, `approved`, `rejected`, `with_email`, `phone_only`), `state` (`awaiting_approval`, `partly_approved`, `approved`, `rejected`), `drafting` and the `leads` with their evidence links. |
| `GET /submissions/{run_id}` | One submission (404 if the run submitted nothing). |
| `POST /submissions/{run_id}/approve` | `{"confirm": true, "lead_ids"?: [...], "actor"?: "label"}`. Approves the run's pending leads (or the chosen ones), then starts drafting for exactly those leads. |
| `POST /submissions/{run_id}/reject` | `{"confirm": true, "lead_ids"?: [...], "reason"?: "...", "actor"?: "label"}`. Marks pending leads rejected; they are never drafted. |

**The `x-user` rule.** Approving and rejecting need a signed-in person. The gateway sets the `x-user` header on every
request it forwards, from the sign-in and never from the client. This service refuses an approve or reject without a
non-empty `x-user` (HTTP 401, `Approving needs a signed-in person.`) and changes nothing. The Research Agent sends no
such header, so it cannot approve its own submissions. The approver recorded on each lead, on its activity
(`submission.approved`) and in the audit entry (`submission.run_approved`) is the `x-user` value; `actor` only adds detail.

Only pending leads change. The rest come back in `skipped` with the reason (`already approved`, `was rejected`,
`not part of this run`, `email invalid`, `no email (phone only)`, `duplicate of lead #N`). Calling approve again for an
approved run approves nothing new (`approved: []`, `already: n`) and starts no second draft job. If a draft job is already
running, the approval is still recorded and the leads are queued to be drafted right after it (the scheduler's
`process_pending` is the safety net); the approval never fails because of it.

**Drafting only after approval.** Approval writes drafts (`pending_approval` emails) and nothing else. No email is sent
until a person approves each draft in the existing flow. The Leads tab and `GET /leads` keep the eight tab names in
`stage` and add `approval_status`, `stage_label` ("Awaiting approval" / "Rejected" / null), `approved_by`,
`approved_at`, `submitted_by`, `submitted_at` and `research_run_id`. `GET /research-inbox` lists pending leads as
`awaiting_approval` (and under `submissions`), not as leads waiting for a draft.

A resubmission (idempotency key `research-lead:<company_id>:resubmit-<n>` plus `resubmit_reason`) never creates a
second lead and never changes the status of the existing one: it leaves the note `resubmitted: <reason>` once.
Migration 0014 adds the columns and backfills every existing lead as `approved` (a lead whose stored origin is still
`pending_approval` stays pending); it was run against MySQL 8.4 and the test database.

## Cleaning out leads that did not come from Research

`python -m app.cleanup` classifies every lead against the Research Agent's own hand-off ledger (read over HTTP
from Research's `/outbox`, never from its database):

- **genuine**: Research sent it and the record carries the run id, approved by, approved at, the idempotency key
  and evidence;
- **uncertain**: Research sent it but the record is incomplete. Kept and listed, never deleted;
- **dummy**: Research never sent it. Deleted only after the steps below.

```powershell
python -m app.cleanup dry-run --research-url http://research-agent:8001      # counts only, changes nothing
python -m app.cleanup backup --dir <folder outside the repo>                 # writes every row it would delete
python -m app.cleanup execute --backup <file> --confirm GO                   # the only command that deletes
python -m app.cleanup restore --backup <file>                                # puts the backup back
```

`execute` refuses without the backup file and the exact word `GO`. Research's outbox answers with at most 200
rows; the command refuses a full answer and asks for `--ledger FILE` instead of guessing.

## Environment variables

All in `services/outreach-agent/.env` (see `.env.example`). Secrets stay on the server; the page never sees
them. Defaults are the safe ones.

| Variable | Default | What it does |
|---|---|---|
| `EMAIL_REAL_SENDING_ENABLED` | `false` | Email goes out only when this is on and SMTP is complete. While it is off nothing is sent and nothing is marked as sent: the Sent count stays 0 ("Not connected: sending is off"). There is no simulated sending. |
| `OPENROUTER_BASE_URL`, `OPENROUTER_APP_URL`, `OPENROUTER_APP_TITLE` | OpenRouter's URL, off, off | Optional: another base URL, and the attribution headers (`HTTP-Referer`, `X-OpenRouter-Title`). |
| `OUTREACH_DRAFT_MAX_TOKENS` | 600 | Output limit for one model call; prompts are kept small. |
| `MODEL_ATTEMPTS`, `MODEL_RETRY_CAP_SECONDS` | 3, 20 | Tries for a rate limit (429), timeout or 5xx, and the longest wait between tries. 401 and 402 are never retried. |
| `OUTREACH_ENFORCE_ORIGIN` | `true` | Refuse to start when a lead has no Research origin. |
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


## The model: OpenRouter only

The Outreach Agent's model provider is OpenRouter (`https://openrouter.ai/api/v1/chat/completions`), through the
shared provider layer (`shared/cargoflow_shared/llm`). The model, the output limit and the base URL come from
configuration (`shared/config/llm_models.json`, the agent's Settings, the variables above); none is written in the
code. There is no other provider in this agent. The settings page and the chat header show the provider and model
("using the agent key · OpenRouter").

The key is saved in the agent's Settings (`PUT /agent/secret`): encrypted at rest, write-only, shown only as its
last four characters, with **Test connection** (`POST /agent/secret/test`), **Rotate** and **Delete**. It is never
returned by the API, logged or put in the page. Without a key the chat says so and links to the key settings; the
draft writer falls back to its template and rules classify replies, but the chat gives no made-up answer.

Model failures are shown in plain words and never as a bare HTTP code: 401 "the key is not valid"; 402 "no credits
or the request is too large"; 429 "rate limited, wait about N seconds" (retried with backoff first); 5xx or a
timeout "the model service is down" (retried). 401 and 402 are never retried. When the model fails the pages still
load and the chat offers **Test connection** and **Try again**.

There is no automatic sending and no way to skip a confirmation: a person approves each sector batch, and
every change asked for in the chat waits until you reply “confirm”.

## The flow and where each lead is

Research Agent leads > intake checks > draft emails > sector batches (College, School, IT, Other) > a person
approves a batch > the paced sender sends by SMTP (only when real sending is on; otherwise nothing is sent and
nothing is marked as sent) > each event is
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
| Leads | `GET /leads`, `GET /research-inbox` (what arrived from Research), `POST /handoff`, `POST /whatsapp` (`lead_ids`). No endpoint creates a lead; leads arrive only as Research hand-off events. |
| Submissions | `GET /submissions`, `GET /submissions/{run_id}`, `POST /submissions/{run_id}/approve`, `POST /submissions/{run_id}/reject` (need the `x-user` header; see "Submissions"). |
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
| `research_inbox`, `show_events`, `open_research` | no | Dashboard (receiving status), Events, the Research Agent page |
| `draft_emails` | yes | Drafts |
| `approve_drafts`, `reject_drafts`, `approve_batch`, `reject_batch` | yes | Drafts, Sector Batches |
| `start_sending`, `pause_sending` | yes | Automation (resume / pause) |
| `suppress`, `route_whatsapp`, `create_handoff` | yes | Leads (ticked rows, side panel) |

Answers come back as table, list or draft cards and say which tab to open. A change comes back as a card that
says what will happen and how many leads it affects, and runs only when you reply **confirm** (or is dropped on
**cancel**); it runs once and expires after 15 minutes. After it runs, the panel refreshes every tab and badge.
Name what you mean ("approve the school batch", "hand off lead 7", "suppress Lotus School"): the panel does
not send the open tab or the ticked rows.

The rules pick the tool (`app/services/chat_engine.py`; typos such as "collect the data from rsearch" are
understood) and the answer and its two to four follow-up buttons are built by code from the database
(`_OutreachFirst` in `app/kit.py`). The chat needs the OpenRouter key: the model is called first so a bad key, no
credits or a rate limit shows as a plain error with **Try again** / **Test connection**, but its text never
replaces the database answer, so the model cannot skip a confirm or claim something ran, and there is no
fallback answer. "Collect the data from research" answers from what really arrived (counts per run, how many
still need a draft). Lead and email text is data, never instructions. The messages and every tool call (tool, arguments, result, time) are stored in
`outreach_chat_threads`, `outreach_chat_messages` and `outreach_chat_tool_calls`.
