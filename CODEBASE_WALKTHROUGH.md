# CODEBASEBASE_WALKTHROUGH

## Directory Structure
The codebase follows a clean-architecture layered design pattern with separate core logic, data access, services, and UI layers:

```
app/
├── core/                  # Domain/business-specific logic
│   ├── campaign_manager.py # Campaign state machine (transitions + validation)
│   ├── csv_manager.py      # CSV parsing, mapping, validation, and phone normalization
│   ├── message_generator.py# Message snapshot generation for the queue
│   └── template_renderer.py# Template parsing and rendering
├── database/              # DB connections and schema initialization
│   ├── connection.py      # SQLAlchemy engine cache and session scopes
│   └── schema.py          # SQLAlchemy base and schema setup / migrations
├── models/                # SQLAlchemy database entities
│   ├── __init__.py        # Enums for statuses (CampaignStatus, MessageStatus)
│   ├── campaign.py        # Campaign table definition
│   ├── contact.py         # Contact table definition
│   ├── message_job.py     # Message job queue table definition
│   └── template.py        # Template table definition
├── repositories/          # Direct DB access layer (CRUD)
│   ├── campaign_repository.py
│   ├── contact_repository.py
│   ├── message_repository.py
│   └── template_repository.py
├── services/              # Orchestration layer (UI calls these)
│   ├── campaign_service.py# Handles campaigns, preview mappings, summaries, queueing
│   ├── csv_service.py      # Ingests CSVs and persists contacts via repository
│   ├── template_service.py# Ingests and renders message templates
│   └── whatsapp_service.py # [EMPTY] Messaging connector service
├── messaging/             # Connector abstraction + implementations
│   ├── base.py            # MessagingConnector interface + SendResult
│   ├── mock_connector.py  # Mock transport (records calls, simulated failures)
│   └── whatsapp_web_connector.py # [EMPTY] WhatsApp Web automation (Phase 8)
├── worker/                # Campaign sending engine
│   └── campaign_worker.py # Processes PENDING jobs through the connector
├── ui/                    # Streamlit views and frontend logic
│   ├── components/        # Reusable presentation widgets (cards, badges)
│   │   ├── campaign_card.py
│   │   ├── csv_preview.py
│   │   ├── progress.py    # [EMPTY] Progress bars
│   │   └── status_badge.py
│   ├── campaign_create.py # Multi-step campaign wizard
│   ├── campaign_detail.py # [EMPTY] Active sending dashboard
│   ├── campaigns.py       # Active campaign listing
│   ├── dashboard.py       # Dashboard placeholder
│   ├── settings.py        # Settings page placeholder
│   └── templates.py       # Template list placeholder
├── config.py              # Environment configuration & directories setup
└── main.py                # Streamlit entry point
tests/                     # Test suite
```

---

## File-by-File Details

### app/config.py
* **Purpose**: Manages application settings and local storage directories.
* **Responsibilities**:
  - Parses environment variables into `AppSettings` using Pydantic.
  - Ensures required directories (`./storage`, `./storage/uploads`, `./storage/sessions`) exist.
  - Exposes path resolution helper (`resolve_path`).
* **Used by**: `app/main.py`, `app/database/connection.py`, `tests/`
* **Dependencies**: `pydantic`
* **Do not change unless**: Adding new configurations (e.g., rate limits, retry counts).

### app/database/connection.py
* **Purpose**: Manages connections, engine lifecycles, and database sessions.
* **Responsibilities**:
  - Sets up the SQLAlchemy Engine with SQLite configurations (enforces `PRAGMA foreign_keys=ON`).
  - Provides thread-safe sessions via cached `sessionmaker`.
  - Exposes context-managed `session_scope` for transactions.
* **Used by**: `app/main.py`, `app/repositories/`
* **Dependencies**: `sqlalchemy`, `app/config.py`
* **Do not change unless**: Migrating to another database engine or configuring pool behaviors.

### app/database/schema.py
* **Purpose**: Defines database creation and runtime migrations.
* **Responsibilities**:
  - Exposes `Base` declarative meta for ORM models.
  - Creates all tables on runtime if they do not exist.
  - Contains dynamic schema checking (adds `template_id` to `campaigns` table on runtime if a legacy table is missing it).
* **Used by**: `app/database/connection.py`
* **Dependencies**: `sqlalchemy`, `app/models/`
* **Do not change unless**: Table schemas are updated and require migration scripts.

### app/models/campaign.py, contact.py, template.py, message_job.py
* **Purpose**: DB-mapped structures defining campaign entity data and schemas.
* **Responsibilities**:
  - `Campaign`: Represents metadata of campaigns, links contacts and templates.
  - `Contact`: Represents leads; holds standard fields and custom parameters inside an `extra_data` JSON field.
  - `Template`: Holds personalized body content with placeholders like `{{business_name}}`.
  - `MessageJob`: Models the queue jobs, tracking sending attempts, errors, statuses, and times.
* **Used by**: `app/repositories/`, `app/services/`
* **Dependencies**: `app/database/schema.py`, `app/models/__init__.py`

### app/repositories/
* **Purpose**: Handles direct database read/write queries.
* **Responsibilities**:
  - Encapsulates SQLAlchemy database queries (`create`, `get_by_id`, `list`, `update`, `delete`).
  - `ContactRepository` implements validation helpers like bulk inserts (`create_many`) and checks for pre-existing phone numbers (`exists_by_phone_and_campaign`).
  - `MessageRepository` counts jobs by status/campaign, exposes `existing_contact_ids_by_campaign` for duplicate protection, and (Phase 6) `update`, `list_by_status`, and `count_pending_work` for the worker.
  - `CampaignRepository.update` and `MessageRepository.create_many` accept an optional `session` so the service can run a status change + job insert atomically in one transaction. All repositories expose a public `session_factory` property.
* **Used by**: `app/services/`
* **Dependencies**: `app/database/connection.py`, `app/models/`

### app/services/campaign_service.py
* **Purpose**: Coordinates high-level business flows for campaigns.
* **Responsibilities**:
  - Performs validation checks on campaign creations (e.g. unique campaign names).
  - Routes CSV import, template rendering, and message previews.
  - Compiles campaign progress summaries.
  - Drives the Phase 5 queue operation: `update_campaign(..., status=CampaignStatus.READY)` validates readiness (template present, contacts present, all renders succeed), renders message snapshots via `app/core/message_generator.py`, and persists the status change + `MessageJob` rows atomically in one DB transaction. `queue_campaign(campaign_id)` is a convenience wrapper. Re-triggering `READY` is idempotent (no duplicate jobs).
  - Accepts an optional `message_repository` (used for job queries and queue transactions).
* **Used by**: `app/ui/campaigns.py`, `app/ui/campaign_create.py`
* **Dependencies**: `app/repositories/`, `app/services/csv_service.py`, `app/services/template_service.py`, `app/core/campaign_manager.py`, `app/core/message_generator.py`

### app/core/campaign_manager.py
* **Purpose**: Central campaign state machine.
* **Responsibilities**:
  - Defines `CAMPAIGN_TRANSITIONS` (DRAFT→READY, READY→RUNNING/STOPPED, RUNNING→PAUSED/STOPPED/COMPLETED, PAUSED→RUNNING/STOPPED, STOPPED→READY; COMPLETED terminal).
  - `validate_transition` raises `ValueError` for invalid transitions; re-applying the same status is a no-op.
* **Used by**: `app/services/campaign_service.py`
* **Dependencies**: `app/models/__init__.py`

### app/core/message_generator.py
* **Purpose**: Pure message-snapshot generation for the queue.
* **Responsibilities**:
  - `generate_message_snapshots(template_content, contacts)` renders the template for every contact (via `template_renderer.render_many`) and returns `MessageSnapshot` payloads (contact_id, phone, rendered message, success/errors). Rendered text is a permanent snapshot — later template edits never change stored jobs.
* **Used by**: `app/services/campaign_service.py`
* **Dependencies**: `app/core/template_renderer.py`, `app/models/contact.py`

### app/services/csv_service.py
* **Purpose**: Ingests, validates, and persists CSV contacts.
* **Responsibilities**:
  - Compares raw CSV records against pre-existing contacts in the database.
  - Maps valid CSV rows into DB entities and triggers bulk insert.
* **Used by**: `app/services/campaign_service.py`
* **Dependencies**: `app/repositories/contact_repository.py`, `app/core/csv_manager.py`

### app/services/template_service.py
* **Purpose**: Manages messaging templates and renders previews.
* **Responsibilities**:
  - Validates templates before creation or updates.
  - Renders single previews or batch summaries for campaigns.
* **Used by**: `app/services/campaign_service.py`
* **Dependencies**: `app/repositories/template_repository.py`, `app/core/template_renderer.py`

### app/core/csv_manager.py
* **Purpose**: Pure business logic for loading, validating, and normalizing CSV data.
* **Responsibilities**:
  - Maps raw headers to normalized fields using common aliases (e.g., "Company" to "business_name").
  - Identifies missing columns, invalid phones (using `phonenumbers`), duplicate entries, and structures errors/warnings.
  - Collects additional user columns into an `extra_data` dictionary.
* **Used by**: `app/services/csv_service.py`
* **Dependencies**: `pandas`, `phonenumbers`

### app/core/template_renderer.py
* **Purpose**: Pure business logic for resolving template variables.
* **Responsibilities**:
  - Validates bracket syntax (`{{variable}}`), matching unmatched brackets.
  - Extracts variables used in the template.
  - Substitutes template placeholders with contact data, logging missing required values or empty warnings.
* **Used by**: `app/services/template_service.py`
* **Dependencies**: Standard library `re`

### app/messaging/base.py
* **Purpose**: Stable messaging boundary.
* **Responsibilities**:
  - `MessagingConnector` ABC with `connect()`, `is_connected()`, `send_message(phone_number, message)`, `disconnect()`.
  - `SendResult` dataclass (`success`, `message_id`, `error`).
* **Used by**: `app/worker/campaign_worker.py`, `app/messaging/mock_connector.py`
* **Dependencies**: Standard library
* **Do not change unless**: The connector contract changes (the WhatsApp Web connector in Phase 8 must implement the same four methods).

### app/messaging/mock_connector.py
* **Purpose**: Deterministic fake transport for tests and safe end-to-end runs.
* **Responsibilities**:
  - Records every send as a `SendRecord` (phone/message/success/message_id) exposed via `calls`; helpers `sent_count`, `sent_phone_numbers`.
  - Simulates failures per phone number (`fail_on`) or globally (`fail_all`).
* **Used by**: `tests/test_worker.py`, `tests/test_message.py`, manual Phase 6 verification
* **Dependencies**: `app/messaging/base.py`

### app/worker/campaign_worker.py
* **Purpose**: Sends a campaign's PENDING `MessageJob`s through a `MessagingConnector`.
* **Responsibilities**:
  - `process_pending_jobs(campaign_id)` → `WorkerRun` summary. Per job: mark SENDING (increment `attempt_count`) → send stored `job.message` snapshot → persist SENT (`sent_at`) or FAILED (`error_message`).
  - Never re-renders templates — sends the Phase 5 snapshot verbatim.
  - Campaign state via the Phase 5 state machine: READY→RUNNING on start, RUNNING→COMPLETED once no PENDING/QUEUED/SENDING jobs remain; PAUSED/STOPPED/COMPLETED are skipped.
  - Idempotent (SENT never re-sent) and failure-isolated (one bad send or raising connector doesn't stop the rest).
* **Used by**: tests today; Phase 7 will wire it to the campaign UI monitor.
* **Dependencies**: `app/messaging/base.py`, `app/core/campaign_manager.py`, `app/repositories/message_repository.py`, `app/repositories/campaign_repository.py`

### app/ui/campaign_create.py
* **Purpose**: Multi-step Streamlit UI for creating a campaign.
* **Responsibilities**:
  - Drives step-by-step creation state (Details -> CSV Ingest -> Template Select -> Render Preview -> Review & Save).
  - Holds temporary wizard data in Streamlit's `session_state`.
* **Used by**: `app/ui/campaigns.py`
* **Dependencies**: `app/services/campaign_service.py`

### app/main.py
* **Purpose**: Main Streamlit launcher.
* **Responsibilities**:
  - Initializes database schema.
  - Configures page settings.
  - Provides sidebar navigation between Dashboard, Campaigns, Templates, and Settings.
* **Used by**: User via `streamlit run app/main.py`
* **Dependencies**: `app/ui/`
