# PROJECT_CONTEXT

## Project Name
WhatsApp Campaign Sender

## Purpose
A local, desktop-oriented application designed to help small business owners, freelancers, and agencies run outbound marketing campaigns. It allows users to import lists of leads via CSV files, validate and normalize contact information locally, design personalized message templates with dynamic placeholders, preview the individual messages, and eventually schedule or queue sending. The primary objective is to facilitate outbound marketing efficiently from the user's desktop without requiring expensive enterprise configurations or API keys.

## Current Technology
The stack contains only local, lightweight libraries:
* **Python** (version 3.11.9)
* **Streamlit** (v1.45+) for the presentation layer
* **SQLite** as the local database engine
* **SQLAlchemy** (v2.0+) for Object-Relational Mapping (ORM) and database transactions
* **pandas** (v2.2+) for handling and processing CSV records
* **phonenumbers** (v9.0+) for validating, checking, and normalizing phone numbers
* **pydantic** (v2.10+) for configuration management and settings models
* **python-dotenv** (v1.0+) for environment variable loading
* **pytest** (v9.1+) for executing the unit test suite

## Product Concept
The workflow operates on the following core sequence:
1. **CSV Upload**: The user uploads a CSV file containing contact records.
2. **Campaign Mapping**: The CSV is associated with a specific Campaign to enforce campaign isolation.
3. **Contacts Validation**: The system parses the CSV, maps common fields (e.g., "phone number" to "phone"), and uses `phonenumbers` to normalize values to E164 format. It flags invalid phone numbers, missing business names, duplicate numbers inside the CSV, and duplicate numbers already present in that campaign.
4. **Template Matching**: The user selects a text message template containing dynamic placeholders (e.g., `{{business_name}}`).
5. **Personalized Message Generation**: The template engine replaces variables with contact-specific details, falling back to safe defaults or flagging errors if required columns (like `business_name` or `phone`) are missing.
6. **Future Sending**: In a future phase, a message queue and background worker thread will route these rendered messages through a messaging connector (Mock or WhatsApp Web browser automation) to run the sending process without blocking the UI.

## Current Scope

### Implemented
* **Database & Schema Initialization**: Complete SQLite schema layout with automatic SQLite foreign key constraints enabled and schema migration helpers (adds `template_id` to campaigns table dynamically).
* **Models**: Full SQLAlchemy representations of `Campaign`, `Contact`, `Template`, and `MessageJob` entities.
* **Repositories**: Clean data access layer (`CampaignRepository`, `ContactRepository`, `TemplateRepository`, `MessageRepository`) wrapping session contexts.
* **CSV Processing Engine**: Robust parsing, alias resolution, and phone validation/normalization.
* **Template Engine**: Dynamic regex-based replacement matching, syntax error detection, and variables extraction.
* **Streamlit Shell**: App routing, navigation sidebar, and mock views for Dashboard, Templates, and Settings.
* **Campaign Creation Wizard**: Step-by-step UI flow (Details Form -> CSV Ingestion and Import Statistics -> Template Selection -> Rendered Messages Preview List -> Draft Campaign Review and Save).

### Not Implemented (Future Phases)
* **Queue & Message Jobs Generation**: Automatic generation of `MessageJob` records in the queue when a campaign starts.
* **Worker Thread**: Background processing engine (`app/worker/campaign_worker.py`) to execute sends asynchronously.
* **Connectors**:
  - `MockConnector` for sending simulation.
  - `WhatsAppWebConnector` using browser automation to send messages.
* **Manage/Create Templates UI**: Streamlit page for creating, listing, updating, and deleting templates (currently handled purely via repositories/services backend).
* **Dashboard View**: UI components to show sending progress, metrics (sent, failed, pending counts), and active campaign statistics.
* **Settings View**: UI fields to configure rate limiting, connection state, and storage paths.
