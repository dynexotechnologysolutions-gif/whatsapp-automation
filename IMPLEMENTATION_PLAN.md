# IMPLEMENTATION_PLAN

## A. Project Understanding

### Goal
Build a local, desktop-oriented WhatsApp campaign sender that lets a user create campaigns, import CSV contacts, choose or create templates, render personalized messages, preview them, and run a campaign through a messaging connector while tracking progress and results.

### Primary Users
- Small business owners
- Freelancers
- Agencies running simple outreach campaigns

### Core Workflow
1. Create a campaign
2. Import CSV contacts
3. Validate contacts and detect duplicates / invalid phone numbers
4. Select or create a message template
5. Render personalized messages
6. Preview messages before sending
7. Review campaign and connect WhatsApp
8. Start the campaign
9. Process pending jobs through a background worker
10. Track results, pause/resume/stop, and show completion state

### Scope
- Campaign management
- CSV import and validation
- Template creation and rendering
- Message job queueing and campaign execution
- Mock connector first, followed by WhatsApp Web connector
- Local persistence using SQLite

### Non-Scope
- CRM features
- AI reply analysis
- Reply reading
- Multi-user support
- Cloud deployment
- Full analytics
- Follow-up automation

### Architecture Direction
The application should remain layered:

Streamlit UI -> Services -> Repositories -> SQLite
                \-> Worker -> Messaging Connector -> WhatsApp

This keeps the campaign engine independent from WhatsApp-specific logic.

---

## B. Current Project Analysis

### Existing Files
The repository already contains a scaffold with:
- Application package under app/
- UI modules under app/ui/
- Core modules under app/core/
- Database files under app/database/
- Models under app/models/
- Repositories under app/repositories/
- Services under app/services/
- Worker and messaging layers under app/worker/ and app/messaging/
- Tests under tests/

### Current State
The project is mostly a structural scaffold and not yet a working application. The main observations are:
- Most Python modules exist as empty or nearly empty placeholders
- The documentation files are present, but the implementation is not wired yet
- Streamlit pages exist but are not connected to real services
- The database layer is not implemented yet
- The worker and messaging layers are not integrated
- Tests exist but are not yet backed by working implementations

### Missing or Weak Areas
- Real database initialization and schema creation
- Concrete model definitions and relationships
- Repository implementation over SQLite/SQLAlchemy
- CSV validation and normalization logic
- Template and rendering engine
- Campaign service orchestration
- Background worker loop
- Mock connector and connector interface
- UI page-to-service wiring
- Environment configuration and startup flow

### Architecture Concerns
- The folder structure matches the intended architecture well, but the implementation must stay disciplined so the UI does not directly handle persistence or sending logic
- The app should avoid introducing unnecessary dependencies beyond the listed stack
- The worker must not depend on Streamlit reruns for lifecycle management
- Campaign isolation must be enforced at the data and service layers

---

## C. Proposed Architecture

### System Architecture
- Streamlit provides the user interface
- Services orchestrate business operations
- Repositories persist data to SQLite
- A worker processes pending message jobs independently from the UI
- Messaging connectors abstract sending transport
- Mock connector is used first for end-to-end testing
- WhatsApp Web connector is implemented later as a separate integration layer

### Module Architecture
- app/ui/: presentation only
- app/services/: use-cases and business orchestration
- app/repositories/: persistence access
- app/core/: reusable domain logic for CSV, templates, and message generation
- app/worker/: background campaign execution loop
- app/messaging/: connector abstraction and implementations
- app/database/: SQLAlchemy engine/session and schema
- app/models/: ORM/domain model definitions

### Database Architecture
SQLite is the persistence store. The app uses SQLAlchemy ORM models with one SQLite file stored locally in the project storage area. Each campaign owns its own contacts, template references, and message jobs.

### Worker Architecture
The worker will:
1. Load the next pending job for a running campaign
2. Check campaign pause/stop state
3. Mark the job as SENDING
4. Call the connector
5. Record result as SENT or FAILED
6. Continue until no eligible pending jobs remain

### Messaging Architecture
A connector interface defines methods such as connect, is_connected, send_message, disconnect. The mock connector is used initially for safe testing, and the WhatsApp Web connector is added later behind the same interface.

### UI Architecture
UI pages remain thin and call services. They should display state, handle inputs, and show feedback without embedding business logic.

---

## D. Implementation Plan

### Phase 0 — Project Foundation
**Objective**
Set up the project foundation so the app can start safely and consistently.

**Why it is needed**
This phase creates the baseline for all later work and reduces project drift.

**Files to create/modify**
- app/config.py
- app/main.py
- app/database/connection.py
- app/database/schema.py
- .env.example
- requirements.txt

**Dependencies**
- None

**Implementation tasks**
1. Define application configuration using environment variables
2. Create SQLite database path and initialization routine
3. Create a simple app entrypoint for Streamlit
4. Ensure the project can start without crashing
5. Add basic logging and safe path handling

**Expected output**
- A runnable local app shell
- Database initialization support

**Testing requirements**
- Import succeeds
- Database file initializes
- Streamlit entrypoint loads

**Acceptance criteria**
- The app starts without exceptions
- The SQLite database can be initialized

**Estimated complexity**
Low

**Depends on previous phases**
None

---

### Phase 1 — Database and Schema
**Objective**
Create the SQLite schema for campaigns, contacts, templates, and message jobs.

**Why it is needed**
Persistence must exist before services or UI can function meaningfully.

**Files to create/modify**
- app/database/schema.py
- app/database/connection.py
- app/models/campaign.py
- app/models/contact.py
- app/models/template.py
- app/models/message_job.py

**Dependencies**
- Phase 0

**Implementation tasks**
1. Define SQLAlchemy models for Campaign, Contact, Template, MessageJob
2. Create foreign keys and indexes
3. Add status columns for campaign and message states
4. Add timestamps for auditing
5. Add initialization helpers

**Expected output**
- Working SQLite schema and ORM models

**Testing requirements**
- Table creation succeeds
- CRUD operations work on a temporary database

**Acceptance criteria**
- Campaigns can be inserted and retrieved
- Message jobs can be linked to a campaign

**Estimated complexity**
Medium

**Depends on previous phases**
Phase 0

---

### Phase 2 — Repositories and Services
**Objective**
Create repository and service layers for CRUD operations and campaign orchestration.

**Why it is needed**
The UI must not talk to SQLAlchemy directly.

**Files to create/modify**
- app/repositories/campaign_repository.py
- app/repositories/contact_repository.py
- app/repositories/template_repository.py
- app/repositories/message_repository.py
- app/services/campaign_service.py
- app/services/template_service.py
- app/services/csv_service.py
- app/services/whatsapp_service.py

**Dependencies**
- Phase 1

**Implementation tasks**
1. Implement basic repository CRUD operations
2. Add campaign-specific filtering and isolation rules
3. Implement service wrappers for campaign and template management
4. Create service methods for loading campaign statistics

**Expected output**
- A stable persistence and service foundation

**Testing requirements**
- Repository tests for create/read/update/delete
- Service tests for campaign creation and template retrieval

**Acceptance criteria**
- Campaigns are stored and fetched by ID
- Templates and contacts are scoped to the correct campaign

**Estimated complexity**
Medium

**Depends on previous phases**
Phase 1

---

### Phase 3 — CSV Processing
**Objective**
Implement CSV ingestion, validation, normalization, and preview.

**Why it is needed**
CSV import is central to the app’s main workflow.

**Files to create/modify**
- app/core/csv_manager.py
- app/services/csv_service.py
- app/ui/components/csv_preview.py

**Dependencies**
- Phase 2

**Implementation tasks**
1. Read uploaded CSV files using pandas
2. Validate required columns: business_name, phone
3. Normalize phone numbers using phonenumbers
4. Detect invalid phone values and duplicates
5. Preserve extra columns for later template variables
6. Build a structured validation result for UI display

**Expected output**
- Import summary with total, valid, invalid, duplicate counts
- Preview table for the UI

**Testing requirements**
- Valid CSV passes
- Missing required columns fails clearly
- Duplicate numbers are detected
- Invalid phone numbers are flagged

**Acceptance criteria**
- CSV can be imported and previewed
- Validation feedback is visible and useful

**Estimated complexity**
Medium

**Depends on previous phases**
Phase 2

---

### Phase 4 — Template System
**Objective**
Implement template storage, validation, rendering, and preview.

**Why it is needed**
Templates are required for campaign personalization and preview.

**Files to create/modify**
- app/core/template_renderer.py
- app/core/message_generator.py
- app/services/template_service.py
- app/ui/templates.py

**Dependencies**
- Phase 2
- Phase 3

**Implementation tasks**
1. Parse template variables using regex or simple token matching
2. Validate that referenced variables exist in the contact data or fallback rules
3. Implement safe placeholders for missing values
4. Generate rendered messages from a contact row and template
5. Support preview for sample contacts

**Expected output**
- Templates can be created and rendered correctly

**Testing requirements**
- Variable substitution works
- Missing values fall back safely
- Unknown variables are detected

**Acceptance criteria**
- A template renders per contact with correct values
- Preview messages appear correctly in the UI

**Estimated complexity**
Medium

**Depends on previous phases**
Phase 2, Phase 3

---

### Phase 5 — Campaign Creation and Review Flow
**Objective**
Implement the end-to-end campaign creation flow from details to review.

**Why it is needed**
This is the primary user journey and must be reliable before worker integration.

**Files to create/modify**
- app/ui/campaign_create.py
- app/ui/campaign_detail.py
- app/ui/campaigns.py
- app/ui/dashboard.py

**Dependencies**
- Phase 2
- Phase 3
- Phase 4

**Implementation tasks**
1. Create a multi-step wizard for campaign creation
2. Store campaign details and selected template
3. Associate imported CSV data with the campaign
4. Show preview cards or sample rendered messages
5. Allow a campaign to move to READY state

**Expected output**
- Users can create a campaign and review it before starting

**Testing requirements**
- Campaign gets created
- Campaign state changes from DRAFT to READY
- Imported contacts are attached to the campaign

**Acceptance criteria**
- A user can create and review a campaign flow without errors

**Estimated complexity**
Medium

**Depends on previous phases**
Phase 2, Phase 3, Phase 4

---

### Phase 6 — Message Queue and Campaign State Management
**Objective**
Create the message job queue and state transitions for campaign execution.

**Why it is needed**
This is the core execution engine for sending campaigns safely.

**Files to create/modify**
- app/core/campaign_manager.py
- app/worker/campaign_worker.py
- app/models/message_job.py
- app/repositories/message_repository.py

**Dependencies**
- Phase 5

**Implementation tasks**
1. Generate message jobs from valid contacts and template
2. Create explicit state transitions for campaigns and jobs
3. Prevent duplicate sending when a job is already SENT
4. Support pause, resume, and stop controls
5. Persist progress and result counts

**Expected output**
- A working queue and state model for execution

**Testing requirements**
- Job creation works
- Pause/stop transitions are respected
- Duplicate jobs are not re-sent

**Acceptance criteria**
- A campaign can be started and progress can be tracked

**Estimated complexity**
High

**Depends on previous phases**
Phase 5

---

### Phase 7 — Mock Messaging Connector
**Objective**
Implement a mock connector so the full campaign engine can be tested without real WhatsApp.

**Why it is needed**
This accelerates development and prevents early reliance on browser automation.

**Files to create/modify**
- app/messaging/base.py
- app/messaging/mock_connector.py
- app/services/whatsapp_service.py

**Dependencies**
- Phase 6

**Implementation tasks**
1. Define a common connector interface
2. Implement mock success/failure behavior
3. Simulate connection status
4. Route the worker through the interface

**Expected output**
- Campaign execution can run end-to-end with mocked sends

**Testing requirements**
- Successful sends become SENT
- Failed sends become FAILED
- Connection issues are surfaced cleanly

**Acceptance criteria**
- The campaign engine runs with the mock connector without external dependencies

**Estimated complexity**
Medium

**Depends on previous phases**
Phase 6

---

### Phase 8 — Background Worker Integration
**Objective**
Connect the worker to the campaign service so processing runs independently from the UI.

**Why it is needed**
The worker must survive Streamlit reruns and remain operational while the UI refreshes.

**Files to create/modify**
- app/worker/campaign_worker.py
- app/services/campaign_service.py
- app/ui/campaign_detail.py

**Dependencies**
- Phase 6
- Phase 7

**Implementation tasks**
1. Start worker threads or a lightweight background loop
2. Refresh campaign state from the database
3. Ensure pause/stop state is checked before each send
4. Save results after each job
5. Update the UI with current status values

**Expected output**
- A campaign can progress from READY to RUNNING and eventually COMPLETED

**Testing requirements**
- Worker processes pending jobs
- Pause and stop commands are honored
- Restarting the app does not lose persisted state

**Acceptance criteria**
- Campaign task progress is visible and persisted

**Estimated complexity**
High

**Depends on previous phases**
Phase 6, Phase 7

---

### Phase 9 — WhatsApp Web Connector
**Objective**
Add the first real transport implementation behind the connector abstraction.

**Why it is needed**
This satisfies the core product requirement while keeping implementation isolated.

**Files to create/modify**
- app/messaging/whatsapp_web_connector.py
- app/services/whatsapp_service.py

**Dependencies**
- Phase 7

**Implementation tasks**
1. Add a connector wrapper for local WhatsApp Web integration
2. Implement connection status checks
3. Keep browser/session handling isolated in this module
4. Surface user-facing errors without exposing raw stack traces

**Expected output**
- The app can connect and send through the connector interface

**Testing requirements**
- Connector interface remains stable
- Connection failure behavior is handled gracefully

**Acceptance criteria**
- The app can report connected/disconnected/error state without breaking campaign logic

**Estimated complexity**
Medium

**Depends on previous phases**
Phase 7

---

### Phase 10 — Streamlit UI Completion
**Objective**
Complete the UI pages and user flows for dashboard, campaigns, templates, and settings.

**Why it is needed**
The app needs to be usable and visually aligned with the documented UX.

**Files to create/modify**
- app/ui/dashboard.py
- app/ui/campaigns.py
- app/ui/campaign_create.py
- app/ui/campaign_detail.py
- app/ui/templates.py
- app/ui/settings.py
- app/ui/components/campaign_card.py
- app/ui/components/status_badge.py
- app/ui/components/progress.py
- app/ui/components/csv_preview.py

**Dependencies**
- Phase 5
- Phase 6
- Phase 8

**Implementation tasks**
1. Build the main navigation shell
2. Show metrics and recent campaigns on the dashboard
3. Implement the campaigns list and campaign detail views
4. Implement templates management and create/edit flows
5. Implement settings page with WhatsApp connection status and simple sending settings

**Expected output**
- A usable Streamlit experience aligned to the UI/UX flow

**Testing requirements**
- Page rendering
- Service calls work
- Empty states and loading states display correctly

**Acceptance criteria**
- Core user flows are available through the UI

**Estimated complexity**
High

**Depends on previous phases**
Phase 5, Phase 6, Phase 8

---

### Phase 11 — Integration and Polish
**Objective**
Wire the application together and remove rough edges.

**Why it is needed**
The app must feel coherent and reliable.

**Files to create/modify**
- app/main.py
- app/ui/**
- app/services/**
- app/worker/**

**Dependencies**
- Phase 10

**Implementation tasks**
1. Connect UI pages to services and repositories
2. Add confirmation dialogs for destructive actions
3. Improve error visibility and loading states
4. Ensure campaign state is displayed correctly
5. Check import/export and local storage paths

**Expected output**
- A coherent MVP experience

**Testing requirements**
- End-to-end smoke flow
- UI state and progress display

**Acceptance criteria**
- A user can complete the main campaign flow without crashing

**Estimated complexity**
Medium

**Depends on previous phases**
Phase 10

---

### Phase 12 — Testing and Regression
**Objective**
Add robust tests around the most important flows.

**Why it is needed**
The system must be safe to use and resilient to changes.

**Files to create/modify**
- tests/test_campaign.py
- tests/test_csv.py
- tests/test_template.py
- tests/test_message.py
- tests/test_worker.py

**Dependencies**
- All prior phases

**Implementation tasks**
1. Add unit tests for CSV parsing and normalization
2. Add tests for template rendering
3. Add tests for campaign state transitions
4. Add tests for worker processing with the mock connector
5. Add lightweight UI smoke tests where practical

**Expected output**
- Confidence in the main business flow

**Testing requirements**
- All tests passing locally

**Acceptance criteria**
- Critical flows are covered by automated regression tests

**Estimated complexity**
Medium

**Depends on previous phases**
All earlier phases

---

### Phase 13 — Final Polish and Hardening
**Objective**
Prepare the app for local use by improving UX and reliability.

**Why it is needed**
The MVP should be dependable, not just functional.

**Files to create/modify**
- README.md
- .gitignore
- app/utils/logger.py
- app/config.py

**Dependencies**
- Phase 12

**Implementation tasks**
1. Improve logs and error messages
2. Add safe configuration defaults
3. Make storage paths consistent
4. Ensure secrets are not committed
5. Final review against the UX and architecture documents

**Expected output**
- A clean, reviewable MVP

**Testing requirements**
- Smoke test the app from scratch

**Acceptance criteria**
- The app is safe to run locally and does not expose sensitive data

**Estimated complexity**
Low

**Depends on previous phases**
Phase 12

---

## E. File-by-File Implementation Map

| File | Responsibility | Depends On | Phase |
|---|---|---|---|
| app/database/connection.py | SQLite engine and session factory | SQLAlchemy | 0 |
| app/database/schema.py | Database initialization and schema | connection.py | 1 |
| app/models/campaign.py | Campaign ORM model | schema.py | 1 |
| app/models/contact.py | Contact ORM model | schema.py | 1 |
| app/models/template.py | Template ORM model | schema.py | 1 |
| app/models/message_job.py | Message job ORM model | schema.py | 1 |
| app/repositories/campaign_repository.py | Campaign persistence | models | 2 |
| app/repositories/contact_repository.py | Contact persistence | models | 2 |
| app/repositories/template_repository.py | Template persistence | models | 2 |
| app/repositories/message_repository.py | Message job persistence | models | 2 |
| app/services/campaign_service.py | Campaign orchestration | repositories | 2 |
| app/services/template_service.py | Template orchestration | repositories | 2 |
| app/services/csv_service.py | CSV import and validation | csv_manager | 3 |
| app/services/whatsapp_service.py | Connector routing and connection status | messaging | 7 |
| app/core/csv_manager.py | CSV parsing and validation | pandas, phonenumbers | 3 |
| app/core/template_renderer.py | Safe template rendering | Python stdlib | 4 |
| app/core/message_generator.py | Rendered message generation | template_renderer | 4 |
| app/core/campaign_manager.py | Campaign state and queue orchestration | services | 6 |
| app/messaging/base.py | Connector interface | Python | 7 |
| app/messaging/mock_connector.py | Mock transport | base.py | 7 |
| app/messaging/whatsapp_web_connector.py | Real connector implementation | base.py | 9 |
| app/worker/campaign_worker.py | Background processing loop | services, connector | 8 |
| app/ui/dashboard.py | Dashboard page | services | 10 |
| app/ui/campaigns.py | Campaign list page | services | 10 |
| app/ui/campaign_create.py | Campaign wizard | services | 10 |
| app/ui/campaign_detail.py | Campaign monitor page | services | 10 |
| app/ui/templates.py | Template management | services | 10 |
| app/ui/settings.py | Settings page | services | 10 |
| app/ui/components/*.py | Reusable UI blocks | Streamlit | 10 |
| app/main.py | Streamlit app entrypoint | UI modules | 11 |

---

## F. Database Design

### Entities

#### Campaign
Fields:
- id: integer primary key
- name: string, required
- category: string, optional
- description: string, optional
- status: string, default DRAFT
- created_at: datetime
- updated_at: datetime
- started_at: datetime, optional
- completed_at: datetime, optional
- template_id: foreign key, optional
- csv_file_path: string, optional
- csv_metadata: JSON/text, optional

Relationships:
- One campaign has many contacts
- One campaign has many message jobs
- One campaign references one template

#### Contact
Fields:
- id: integer primary key
- campaign_id: foreign key
- row_number: integer
- data: JSON/text containing all imported row values
- normalized_phone: string, optional
- is_valid: boolean
- is_duplicate: boolean
- status: string, optional
- created_at: datetime

Relationships:
- Belongs to exactly one campaign

#### Template
Fields:
- id: integer primary key
- campaign_id: foreign key, optional
- name: string
- body: text
- variables: JSON/text, optional
- created_at: datetime
- updated_at: datetime

Relationships:
- Can be shared broadly or attached to a campaign
- For V1, it is simplest to keep templates as reusable records and link them to campaigns as needed

#### MessageJob
Fields:
- id: integer primary key
- campaign_id: foreign key
- contact_id: foreign key, optional
- row_number: integer
- phone: string
- message: text
- status: string, default PENDING
- attempts: integer, default 0
- error_message: text, optional
- created_at: datetime
- updated_at: datetime
- processed_at: datetime, optional

Relationships:
- Belongs to one campaign and one contact

### Campaign Isolation
Campaign isolation is enforced by:
- always filtering contacts, templates, and message jobs by campaign_id
- repository methods that require a campaign scope
- no cross-campaign queries without an explicit campaign parameter

### Indexes and Constraints
- Index on campaign_id for all child tables
- Index on status for campaigns and jobs
- Unique constraint on template name where appropriate
- Not-null constraints on required human-facing fields

---

## G. State Machines

### Campaign States
DRAFT -> READY -> RUNNING -> PAUSED -> RUNNING -> COMPLETED
Alternative terminal state: STOPPED

Allowed transitions:
- DRAFT -> READY
- READY -> RUNNING
- RUNNING -> PAUSED
- PAUSED -> RUNNING
- RUNNING -> STOPPED
- RUNNING -> COMPLETED
- PAUSED -> STOPPED

Invalid transitions:
- READY -> COMPLETED directly
- RUNNING -> READY
- COMPLETED -> RUNNING

### Message States
PENDING -> QUEUED -> SENDING -> SENT
Failure path: SENDING -> FAILED
Other states: SKIPPED, CANCELLED

Rules:
- A job that is already SENT must never be retried automatically
- A paused or stopped campaign should stop new jobs from entering SENDING
- Retry should be explicit and user-driven

---

## H. Testing Strategy

### Unit Tests
- CSV validation and normalization
- Phone number parsing and duplicate detection
- Template variable parsing and rendering
- Campaign state transitions
- Message state transitions
- Repository CRUD behavior

### Integration Tests
- Create campaign -> import CSV -> create template -> render preview -> start worker -> process jobs
- Mock connector success and failure flows
- Campaign pause and resume behavior

### UI Testing
- Dashboard loads
- Campaign creation flow works
- CSV upload and preview appear correctly
- Template preview shows rendered messages
- Progress and status updates are visible

### Suggested Test Order
1. Core CSV / template logic
2. Repository and service logic
3. Worker and mock connector
4. UI wiring

---

## I. Risks & Mitigation

| Risk | Probability | Impact | Mitigation |
|---|---|---|---|
| Streamlit reruns reset temporary UI state | High | Medium | Keep persistent state in database and services; avoid relying on Streamlit session state for core operations |
| Background worker lifecycle is unclear | High | High | Keep worker independent from UI and persist state in the database |
| SQLite concurrency issues | Medium | Medium | Keep writes simple and serialize worker access per campaign |
| Duplicate sending after refresh or restart | Medium | High | Track message state persistently and guard against SENT jobs |
| WhatsApp connection failures | High | Medium | Use connector abstraction and show clear user-facing errors |
| CSV data quality problems | High | Medium | Validate and preview before campaign start |
| Large CSV files affect performance | Medium | Medium | Limit preview size initially and process rows in batches |
| Browser/session persistence for WhatsApp Web | Medium | High | Keep connector responsibilities isolated and treat session management as a later refinement |

---

## J. Critical Path

The fastest route to a working MVP is:
1. Project foundation
2. Database and schema
3. Models and repositories
4. CSV import and validation
5. Template rendering
6. Campaign creation and review flow
7. Message job generation
8. Mock worker and mock connector
9. Campaign detail and progress UI
10. Integration testing
11. Optional WhatsApp Web connector

This sequence delivers the smallest usable path quickly while keeping architecture integrity intact.

---

## K. Estimated Development Effort

| Phase | Estimated Effort |
|---|---:|
| Phase 0 — Foundation | 1 session |
| Phase 1 — Database | 1 session |
| Phase 2 — Repositories and services | 1–2 sessions |
| Phase 3 — CSV | 1 session |
| Phase 4 — Templates | 1 session |
| Phase 5 — Campaign flow | 1–2 sessions |
| Phase 6 — Queue and state | 1–2 sessions |
| Phase 7 — Mock connector | 1 session |
| Phase 8 — Worker integration | 1–2 sessions |
| Phase 9 — WhatsApp Web connector | 1 session |
| Phase 10 — UI completion | 2 sessions |
| Phase 11 — Integration and polish | 1 session |
| Phase 12 — Testing | 1 session |
| Phase 13 — Final hardening | 0.5 session |

### MVP Milestone
The earliest practical MVP should support:
- Create campaign
- Import CSV
- Choose template
- Preview messages
- Start campaign
- Worker processes message jobs through the mock connector
- Results are saved and displayed

### Production Readiness for Local Use
To make the MVP production-ready for local use, the next additions would be:
- More robust error handling and retry behavior
- Cleaner WhatsApp Web connection lifecycle
- Better logging and diagnostics
- More complete UI polish and confirmation flows

---

## Implementation Notes for AI Execution
1. Do not implement the entire project in one shot.
2. Complete one phase at a time.
3. Run tests after each phase.
4. Keep UI logic separate from services and persistence.
5. Keep messaging integration behind a connector abstraction.
6. Avoid introducing dependencies that are not justified by the scope.
