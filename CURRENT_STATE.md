# CURRENT_STATE

## Phase Status

**Phase 4 — COMPLETED**
**Phase 5 — COMPLETED** (Queue + State Machine — verified at the Phase 5 checkpoint: `pytest` → 58 passed, 0 skipped; queue flow smoke-tested; Streamlit app starts).
**Phase 6 — COMPLETED** (Mock Worker + Connector — verified at the Phase 6 checkpoint: `pytest` → 75 passed, 0 skipped; full queue→worker→mock-send flow smoke-tested on a temp DB; Streamlit app starts).
**Phase 7 — COMPLETED** (Complete Campaign UI — verified at the Phase 7 checkpoint: `pytest` → 84 passed, 0 skipped; all four pages render via Streamlit AppTest without exceptions; `streamlit run app/main.py` boots with HTTP 200).

* **Phase 4 works**: Campaign creation wizard (Details → Import CSV/Validate/Preview → Import Contacts → Select Template → Preview Personalized Messages → Review → Save), campaign persistence as `DRAFT`, template_id persistence, contact isolation, template rendering previews.
* **Phase 5 works**: Central campaign state machine, `DRAFT → READY` queue operation that generates persistent `MessageJob` rows (rendered message snapshots, status `PENDING`), readiness validation, idempotent re-queueing, duplicate protection, campaign isolation of jobs, atomic (single-transaction) state change + job creation.
* **Phase 6 works**: Connector interface (`MessagingConnector` in `app/messaging/base.py`), `MockConnector` (records calls, simulated per-phone/global failures), and `CampaignWorker.process_pending_jobs(campaign_id)` which sends PENDING jobs through the connector. The worker marks jobs SENDING (increments `attempt_count`), sends the stored message snapshot (never re-renders the template), persists SENT (`sent_at`) / FAILED (`error_message`), auto-transitions READY→RUNNING→COMPLETED via the Phase 5 state machine, skips PAUSED/STOPPED/COMPLETED campaigns, is idempotent (SENT never re-sent), isolates failures (one bad send doesn't stop the rest), and re-reads campaign status between jobs so Pause/Stop is honoured mid-pass.
* **Phase 7 works**: Dashboard with real metrics (campaigns/contacts/jobs, sent, pending work, campaigns by status) and recent-campaign navigation; Campaigns list with batched summaries, status filter, search, per-card progress and quick actions; Campaign Detail monitor with start/pause/resume/stop controls (two-step stop confirmation), progress bar, paginated message-job table and contact list; Templates page with create/edit/delete + usage counts and safe deletion; Settings page showing config and connector status; `nav_page` session key so pages can navigate programmatically. `CampaignService.start_campaign` runs the worker on a daemon thread so the Streamlit request never blocks (`wait=True` for deterministic tests).
* **What was tested**: 84 automated tests (no skips) + Streamlit AppTest smoke of all four pages + a live `streamlit run` boot (HTTP 200). Phase 7 tests cover batched summaries, dashboard metrics, campaign stats/progress, the synchronous start→COMPLETED lifecycle, invalid start from COMPLETED, pause/resume/stop transitions, worker pause mid-pass, template safe delete, and progress semantics.
* **What remains**: Phase 8 (WhatsApp Web connector), Phase 9 (integration). Phase 7 has no open items.
* **What the next phase is**: Phase 8 — WhatsApp Web connector (`app/messaging/whatsapp_web_connector.py`, `app/services/whatsapp_service.py` currently empty).

## What Works Right Now?
* **Campaign Configurations & Persistence**: Users can input campaign details (name, category, description) via the Streamlit UI and save them as `DRAFT` status inside a local SQLite database. Campaign name uniqueness is strictly validated.
* **Lead CSV Upload & Ingestion**: The application successfully reads uploaded CSV files. Headers are mapped dynamically (e.g. "business name", "company", "Company Name" all map to `business_name`).
* **Lead Validation**:
  - Checks if required headers (`business_name`, `phone`) are present.
  - Normalizes phone numbers to standard E164 formats using `phonenumbers`.
  - Flags duplicate phone numbers in the CSV or pre-existing contacts already in the target campaign.
  - Reports validation statistics (valid, duplicate, invalid count) alongside a detailed preview grid.
  - Allows bulk database importation of valid leads.
* **Dynamic Template Parsing & Rendering**: The engine scans template contents for variable brackets (`{{variable}}`), confirms formatting syntax is correct, and renders contact personalized messages by mapping dictionary properties or extra columns stored in `extra_data`.
* **Campaign Save (Phase 4)**: The campaign wizard Review step shows the selected template and contact/validation counts, and Save persists the campaign — including the selected `template_id` — as a `DRAFT` in SQLite without creating message jobs.
* **Sidebar Navigation**: Navigation works between the Dashboard, Campaigns, Templates, and Settings routes; the sidebar radio is bound to `nav_page` so pages can switch programmatically.
* **Dashboard**: Live metrics — total campaigns/contacts/jobs, messages sent, pending work, campaigns by status — plus the 5 most recent campaigns with one-click open.
* **Campaign list + detail**: Batched summaries (contact counts + template names), status filter and search, per-card progress bars and quick actions. The Campaign Detail monitor shows created/started/completed/template info, job totals, a progress bar, Start/Pause/Resume/Stop controls (Stop needs a two-step confirmation), a paginated message-job table, and the contact list.
* **Template management**: Create/edit/delete templates with per-template usage counts and safe deletion (deletion is blocked with a clear error while a campaign or message job references the template).
* **Background worker wiring**: `Start`/`Resume` run `CampaignWorker` on a daemon thread (campaign stays responsive in the UI); Pause/Stop is honoured at the next job boundary because the worker re-reads campaign status between jobs.
* **Comprehensive Tests**: 84 tests total (all passing, no skips) verifying CSV normalizations, configurations, template syntax, database constraint relationships, repositories, the Phase 4 campaign creation flow, the Phase 5 queue/state machine, the Phase 6 worker + mock connector, and the Phase 7 UI/service layer (summaries, metrics, stats/progress, start/pause/resume/stop lifecycle, worker pause mid-pass, template safe delete).

---

## What Does Not Work?
* **Real WhatsApp sending**: Only the mock connector exists. The WhatsApp Web connector is empty (Phase 8).
* **Durable background sending**: `Start`/`Resume` kick a per-campaign daemon thread; the worker does not survive a Streamlit restart and there is no persistent queue worker/loop (Phase 8/9 consideration).
* **Editable settings**: The Settings page displays configuration read-only; editing settings from the UI is not implemented.

---

## What is Partially Implemented?
* **Background worker lifecycle**: The worker runs per-campaign on a daemon thread when started from the UI (and honours Pause/Stop mid-pass), but there is no durable queue worker/loop that survives app restarts.
* **Legacy components**: The older `campaign_card.py` and `csv_preview.py` helpers are still used by the Phase 4 wizard; the Phase 7 pages use the new `progress.py` and `status_badge.py` components.

---

## Database Schema

### Database Engine
SQLite stored locally at the path configured by `DATABASE_URL` (defaults to `./storage/app.db`).

### Tables & Indexes

#### campaigns
* `id` (Integer, Primary Key, Auto-increment)
* `name` (String(255), Unique, Not Null)
* `category` (String(100), Nullable)
* `description` (Text, Nullable)
* `status` (Enum: CampaignStatus, default `DRAFT`, Not Null)
* `template_id` (ForeignKey `templates.id` on delete `SET NULL`, Index, Nullable)
* `created_at` (DateTime with timezone, Not Null)
* `updated_at` (DateTime with timezone, Not Null)
* `started_at` (DateTime with timezone, Nullable)
* `completed_at` (DateTime with timezone, Nullable)

#### contacts
* `id` (Integer, Primary Key, Auto-increment)
* `campaign_id` (ForeignKey `campaigns.id` on delete `CASCADE`, Index, Not Null)
* `business_name` (String(255), Not Null)
* `owner_name` (String(255), Nullable)
* `phone` (String(32), Index, Not Null)
* `city` (String(255), Nullable)
* `website` (String(255), Nullable)
* `instagram` (String(255), Nullable)
* `email` (String(255), Nullable)
* `notes` (Text, Nullable)
* `extra_data` (JSON, default empty dictionary, Not Null)
* `created_at` (DateTime with timezone, Not Null)

#### templates
* `id` (Integer, Primary Key, Auto-increment)
* `name` (String(255), Unique, Not Null)
* `description` (Text, Nullable)
* `content` (Text, Not Null)
* `created_at` (DateTime with timezone, Not Null)
* `updated_at` (DateTime with timezone, Not Null)

#### message_jobs
* `id` (Integer, Primary Key, Auto-increment)
* `campaign_id` (ForeignKey `campaigns.id` on delete `CASCADE`, Index, Not Null)
* `contact_id` (ForeignKey `contacts.id` on delete `CASCADE`, Index, Not Null)
* `template_id` (ForeignKey `templates.id` on delete `RESTRICT`, Not Null)
* `phone` (String(32), Not Null)
* `message` (Text, Not Null)
* `status` (Enum: MessageStatus, default `PENDING`, Index, Not Null)
* `attempt_count` (Integer, default 0, Not Null)
* `error_message` (Text, Nullable)
* `created_at` (DateTime with timezone, Not Null)
* `updated_at` (DateTime with timezone, Not Null)
* `sent_at` (DateTime with timezone, Nullable)
* **Constraints**: Unique index `uq_message_jobs_campaign_contact` on columns `(campaign_id, contact_id)`.

---

## Services & Repositories

### Services
* `CampaignService`: Manages campaign operations, references repositories, handles CSV mapping triggers, builds statistical summaries, drives the Phase 5 queue operation (`update_campaign(status=READY)` / `queue_campaign` — validates readiness, renders message snapshots, and atomically persists campaign status + MessageJobs). Phase 7 adds `get_campaign_summaries` (batched contact counts + template names), `get_campaign_stats` (aggregated job counts + `progress_fraction`), `get_dashboard_metrics`, and the lifecycle actions `start_campaign`/`pause_campaign`/`resume_campaign`/`stop_campaign` (start/resume kick the worker on a daemon thread; `wait=True` runs synchronously for tests).
* `CSVService`: Handles CSV validation rules matching existing contacts in campaigns and triggers bulk persistence.
* `TemplateService`: Validates template bracket structures, creates entries, renders previews. Phase 7 adds `get_template_usage` (job + campaign reference counts) and `delete_template_safe` (raises `ValueError` when the template is still in use).

### Core (state machine + queue generation)
* `campaign_manager.py`: Central campaign state machine (`CAMPAIGN_TRANSITIONS` + `validate_transition`).
* `message_generator.py`: Renders a template against contacts and returns immutable `MessageSnapshot` payloads used to build `MessageJob` rows.

### Messaging + Worker (Phase 6)
* `messaging/base.py`: `MessagingConnector` ABC (`connect`/`is_connected`/`send_message`/`disconnect`) + `SendResult`. The stable sending boundary.
* `messaging/mock_connector.py`: `MockConnector` — records every send (`calls`, `sent_count`, `sent_phone_numbers`), simulates per-phone (`fail_on`) or global (`fail_all`) failures.
* `worker/campaign_worker.py`: `CampaignWorker.process_pending_jobs(campaign_id)` — sends PENDING jobs through the connector (SENDING → SENT/FAILED, `attempt_count`, `sent_at`, `error_message`), auto-transitions READY→RUNNING→COMPLETED, honors PAUSED/STOPPED/COMPLETED, idempotent and failure-isolated. Returns a `WorkerRun` summary. Re-reads the campaign status between every job so Pause/Stop triggered mid-pass leaves the remaining jobs PENDING.

### Repositories
* `CampaignRepository`: Handles CRUD queries on `campaigns`; Phase 7 adds `count_total`, `count_by_status`, `counts_by_status`, `count_by_template`.
* `ContactRepository`: Handles CRUD queries on `contacts` (e.g. bulk insertion, phone filters, counting); Phase 7 adds `count_total`, `count_by_campaign_ids`.
* `TemplateRepository`: Handles CRUD queries on `templates`.
* `MessageRepository`: Handles CRUD queries on `message_jobs`; Phase 6 adds `update` (optional shared `session`), `list_by_status`, `count_pending_work`; Phase 7 adds `count_total`, `count_by_template`, `counts_by_status` (single grouped query per campaign or globally) and paginated `list_by_campaign` (`limit`/`offset`).

---

## UI Flow
1. Sidebar navigation redirects the user to the "Campaigns" route.
2. Clicking **+ Create Campaign** launches the campaign creation wizard in `session_state`.
3. Step 1: Input name, category, description. Saved as draft.
4. Step 2: Upload CSV, inspect validation metrics (duplicates, invalid rows), click **Import Contacts**.
5. Step 3: Select template from dropdown list, preview raw contents.
6. Step 4: Inspect rendered personalized messages preview.
7. Step 5: Review Campaign dashboard (shows the selected template and validation counts), click **Save Campaign** to persist the campaign and its template as a `DRAFT` and return to the main campaigns list.

---

## Tests
* **Number of Tests**: 84 (all passing, no skips)
* **Latest Test Command**: `.venv\Scripts\pytest`
* **Latest Result**: 84 passed
* **Known Failing Tests**: None

---

## Known Bugs
* None identified in current features.

---

## Technical Debt
* **Partial — Repository Transaction Isolation**: Phase 5 introduced optional `session` parameters on `CampaignRepository.update` and `MessageRepository.create_many` plus a public `session_factory` property, enabling single-transaction queue operations. Other repository methods (and multi-step flows beyond queueing) still open their own sessions; a full unit-of-work at the service layer remains a possible future refactor.
* **Per-campaign worker thread**: `Start`/`Resume` run `CampaignWorker` on a daemon thread; it does not survive a Streamlit restart and there is no persistent queue worker/loop. A durable background worker (with retries) is a Phase 8/9 candidate.
* **Country Region Code parameter**: CSV parsing uses a hardcoded default region code `"IN"` for `phonenumbers` validation. This should be made configurable in `AppSettings`.
