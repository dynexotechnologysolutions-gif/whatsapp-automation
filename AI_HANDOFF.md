# AI HANDOFF

YOU ARE TAKING OVER AN EXISTING PROJECT.
DO NOT REBUILD THE PROJECT FROM SCRATCH.
DO NOT ASSUME THE DOCUMENTATION IS PERFECT.
INSPECT THE CODE FIRST.

---

## First Steps
1. **Read PROJECT_CONTEXT.md**: Understand the project's goals, technologies, and implementation scope.
2. **Read ARCHITECTURE_DECISIONS.md**: Familiarize yourself with frontend, database, and connection isolation designs.
3. **Read USER_WORKFLOW.md**: Walk through the UI flow step-by-step.
4. **Read CODEBASE_WALKTHROUGH.md**: Get structural familiarity with source packages and files.
5. **Read IMPLEMENTATION_STATUS.md**: Identify what is complete and what is unimplemented.
6. **Read CURRENT_STATE.md**: Review what works, what does not, and database schemas.
7. **Read the existing SKILL.md**: Read the `developing-with-streamlit` skill guidelines.
8. **Inspect the source code**: Validate file contents and architectural constraints.
9. **Run the tests**: Verify the environment setup.

```
Documentation
    ↓
Actual source code
    ↓
Tests
    ↓
Determine real state
    ↓
Continue development
```

---

## Current Phase

Phase 6 — Mock Worker + Connector (COMPLETED — this handoff is for Phase 7).

## Phase Status

Phase 6 COMPLETED (verified during the Phase 6 implementation).

## Verified Test Result

`pytest` → **75 passed, 0 skipped** (75 collected).

## Skipped Tests

None.

## Completed Phase 6 Workflow

```
Campaigns
    ↓
Create Campaign (DRAFT)
    ↓
Import CSV / Contacts
    ↓
Select Template
    ↓
Save Campaign (DRAFT, template_id persisted)
    ↓
Queue / Prepare Campaign  →  DRAFT → READY
    ↓
Generate MessageJobs (PENDING, rendered snapshots)
    ↓
CampaignWorker.process_pending_jobs(campaign_id)
    ↓
MessagingConnector.send_message(job.phone, job.message)
    ↓
PENDING → SENDING → SENT | FAILED
    ↓
No PENDING/QUEUED/SENDING jobs remain → RUNNING → COMPLETED
```

Verified facts:

- `MessagingConnector` (`app/messaging/base.py`) is the stable sending boundary: `connect()`, `is_connected()`, `send_message(phone, message) → SendResult(success, message_id, error)`, `disconnect()`. The worker depends only on this interface — not on `MockConnector`.
- `MockConnector` (`app/messaging/mock_connector.py`) records every send (`calls` → `SendRecord(phone_number, message, success, message_id)`) with helpers `sent_count`/`sent_phone_numbers`; simulates per-phone failures via `fail_on=[...]` and global failures via `fail_all=True`. No real WhatsApp involved.
- `CampaignWorker.process_pending_jobs(campaign_id)` → `WorkerRun(campaign_found, processed, sent, failed, skipped, campaign_status)`. Per job: mark **SENDING** (increment `attempt_count`) → call connector → persist **SENT** (`sent_at`) or **FAILED** (`error_message`). A raising connector is caught and recorded as a failure.
- The worker sends the **stored snapshot** (`job.message`); it never re-renders the template. Template edits after queueing never change what is sent.
- Campaign state via the Phase 5 state machine: **READY → RUNNING** on start (sets `started_at`), **RUNNING → COMPLETED** once no PENDING/QUEUED/SENDING jobs remain (sets `completed_at`). **PAUSED / STOPPED / COMPLETED** campaigns are not processed (jobs stay PENDING; `skipped` reflects how many).
- Idempotency: only PENDING jobs are ever picked up — SENT jobs are never re-sent, and re-running the worker sends nothing new.
- Isolation: one failing send does not stop the remaining jobs; campaigns are fully isolated (processing campaign A never touches campaign B's jobs).

## Important Implementation Details

- **State machine** (`app/core/campaign_manager.py`): `CAMPAIGN_TRANSITIONS` + `validate_transition`/`is_valid_transition`. Valid: DRAFT→READY, READY→RUNNING, READY→STOPPED, RUNNING→PAUSED, PAUSED→RUNNING, RUNNING→STOPPED, PAUSED→STOPPED, RUNNING→COMPLETED, STOPPED→READY. COMPLETED is terminal; same-status is a no-op. Invalid transitions raise `ValueError("Invalid campaign status transition from X to Y")`. The worker calls `validate_transition` before each transition it makes.
- **Message snapshots** (`app/core/message_generator.py`): `generate_message_snapshots(template_content, contacts)` → `MessageSnapshot` payloads using `template_renderer.render_many`. `MessageJob.message` stores the rendered snapshot permanently.
- **Worker construction** (`app/worker/campaign_worker.py`): `CampaignWorker(connector, message_repository=None, campaign_repository=None)`. In production the repos default via `get_session_factory()`; in tests inject repos built from the test session factory.
- **Repository additions** (`app/repositories/message_repository.py`): `update(message_job_id, *, session=None, **changes)`, `list_by_status(campaign_id, *statuses)`, `count_pending_work(campaign_id)` (counts PENDING/QUEUED/SENDING). Existing Phase 5 methods unchanged.
- **`CampaignService.update_campaign`** takes an optional `status` parameter. `status=READY` triggers `_queue_campaign`. Non-READY transitions (RUNNING/PAUSED/STOPPED/COMPLETED) validate against the table and set status (RUNNING sets `started_at`, COMPLETED sets `completed_at`). Phase 7 UI should use this service method for pause/resume/stop controls (or the repositories directly, as the worker does).
- **Atomicity**: the queue operation uses one session (from `self._session_factory`). `CampaignRepository.update` and `MessageRepository.create_many` accept an optional `session`; repositories expose a public `session_factory` property.

## Phase 6 Files Modified / Created

- `app/messaging/base.py` (implemented from stub — `MessagingConnector` + `SendResult`)
- `app/messaging/mock_connector.py` (implemented from stub — `MockConnector` + `SendRecord`)
- `app/worker/campaign_worker.py` (implemented from stub — `CampaignWorker` + `WorkerRun`)
- `app/repositories/message_repository.py` (`update`, `list_by_status`, `count_pending_work`)
- `tests/test_worker.py` (new — 11 tests)
- `tests/test_message.py` (new — 6 tests)
- `IMPLEMENTATION_STATUS.md`, `CURRENT_STATE.md`, `CODEBASE_WALKTHROUGH.md`, `AI_HANDOFF.md`, `ARCHITECTURE_DECISIONS.md`

No models or database schema changed. No UI changed.

## Known Limitations

- The worker is a **synchronous single pass** — there is no background thread/loop yet, and nothing in the UI invokes it. Wiring worker execution to the UI (start/pause/resume/stop) is Phase 7.
- No retry logic: a FAILED job stays FAILED unless re-queued (`STOPPED → READY` creates jobs only for contacts that don't already have one).
- Only the mock connector exists; real WhatsApp sending is Phase 8.

## Current Architecture

- **UI layer**: `app/ui/campaigns.py` (list view), `app/ui/campaign_create.py` (multi-step wizard using `st.session_state`), sidebar routing in `app/main.py`. Dashboard/Templates/Settings are placeholders; `campaign_detail.py` and `components/progress.py` are empty stubs (Phase 7).
- **Service layer**: `CampaignService` orchestrates repositories + `CSVService` + `TemplateService`; owns the Phase 5 queue operation and state transitions.
- **Messaging layer**: `MessagingConnector` interface (`base.py`) + `MockConnector` (`mock_connector.py`).
- **Worker**: `CampaignWorker` (`app/worker/campaign_worker.py`) — independent of the UI; reads/writes via repositories.
- **Core**: `campaign_manager.py` (state machine), `message_generator.py` (snapshots), `csv_manager.py`, `template_renderer.py`.
- **Repositories**: `CampaignRepository`, `ContactRepository`, `TemplateRepository`, `MessageRepository` — each exposes a `session_factory`; `CampaignRepository.update` and `MessageRepository.create_many` accept an optional shared `session` for atomic multi-repository transactions.
- **Database**: SQLite at `DATABASE_URL` (default `./storage/app.db`), schema auto-initialized on startup; `PRAGMA foreign_keys=ON` enforced via engine event.
- **Models**: `Campaign` (status default `DRAFT`), `Contact`, `Template`, `MessageJob` (status default `PENDING`, unique constraint `uq_message_jobs_campaign_contact` on `(campaign_id, contact_id)`).

## Next Phase

Phase 7 — Complete Campaign UI

Expected Phase 7 responsibilities (per IMPLEMENTATION_STATUS.md / IMPLEMENTATION_PLAN.md):

- Real **Dashboard** metrics (`app/ui/dashboard.py`): sent/failed/pending counts, progress bars/charts across campaigns.
- **Template manager** page (`app/ui/templates.py`): list and creation of templates (the CRUD service already exists).
- **Settings** page (`app/ui/settings.py`): path configurations and WhatsApp login state.
- **Campaign execution monitor** (`app/ui/campaign_detail.py`, currently 0 bytes): progress view + start/pause/resume/stop controls that drive `CampaignWorker` and the state machine (use `CampaignService.update_campaign(..., status=...)` for RUNNING/PAUSED/STOPPED and `queue_campaign` for READY).
- **Progress component** (`app/ui/components/progress.py`, currently 0 bytes): reuse `MessageRepository.count_by_status` / `count_pending_work` for live progress.
- Wire a start action to actually run `CampaignWorker.process_pending_jobs(campaign_id)` with a `MockConnector` (worker is synchronous; a thread/loop wrapper can be introduced here or in a later phase — respect the "worker independent of Streamlit lifecycle" rule).
- Tests for the new UI behavior where feasible; keep `pytest` green.

Do **not** implement Phase 8 (WhatsApp Web connector) during Phase 7.

## Important

- DO NOT modify Phases 4–6 unnecessarily.
- DO NOT restart the project.
- DO NOT implement WhatsApp Web yet (Phase 8).
- DO NOT implement WhatsApp API.
- DO NOT implement AI reply detection.
- The next agent must inspect the repository before starting Phase 7.
- Use the repository's actual terminology (`CampaignStatus`/`MessageStatus` enums in `app/models/__init__.py` define the real states; check them first).

---

## Known Risks
* **WhatsApp Web Automation Reliability**: Browser UI changes, unexpected dialogs, and network drops can break browser automation scripts.
* **Session Persistence**: Managing chromium profile cookies and session tokens across app restarts.
* **WhatsApp Rate Limiting**: Sending too many messages too quickly can result in account bans.
* **CSV Data Quality**: Handling malformed numbers, foreign characters, or missing fields gracefully.
* **Large CSV Performance**: Importing thousands of contacts in a single transaction can block database threads and freeze the Streamlit UI.
* **Streamlit Session State**: Streamlit clears page state caches on reruns if they are not persistently stored or mapped to model states.

---

## Verification Commands

### Install Dependencies
```powershell
.venv\Scripts\pip install -r requirements.txt
```

### Run Tests
```powershell
.venv\Scripts\pytest
```

### Start Streamlit Application
```powershell
.venv\Scripts\streamlit run app/main.py
```

### Database Initialization
The database schema initializes automatically on application startup in `app/main.py`.

---

## Final Handoff Summary

### CURRENT PROJECT STATE
=====================

* **Completed**: Project foundation configuration setup, SQLite Database and ORM models, repository layers, Pandas-based CSV normalization, Regex-based Template Rendering, the Campaign creation wizard (Phase 4), the Queue + State Machine (Phase 5), and the Mock Worker + Connector (Phase 6 — connector interface, mock connector, and a campaign worker that sends PENDING MessageJobs through the connector with SENT/FAILED results, idempotency, isolation, and READY→RUNNING→COMPLETED transitions).
* **In Progress**: None.
* **Next**: Phase 7 — Complete Campaign UI (Dashboard metrics, Templates page, Settings page, and the campaign execution monitor with start/pause/resume/stop controls that drive the worker).
* **Do Not Implement Yet**: WhatsApp Web browser launchers, WhatsApp API, AI reply detection, or the real connector (Phase 8).
* **Important Constraints**: Preserve SQLite foreign key settings (`PRAGMA foreign_keys=ON`), keep database queries isolated within repositories, and route campaign business logic through the service layer. The worker must stay independent of Streamlit lifecycle. Do not start Phase 7 automatically — it is requested separately.
* **Known Issues**: None.
* **Verification Command**: `.venv\Scripts\pytest` — expected result: 75 passed, 0 skipped.
