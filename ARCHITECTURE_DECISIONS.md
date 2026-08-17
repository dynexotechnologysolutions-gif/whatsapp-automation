# ARCHITECTURE_DECISIONS

## Frontend: Why Streamlit?
Streamlit was selected to support rapid desktop prototyping. It allows developers to build functional user interfaces quickly in Python without requiring a separate web framework (like React or Vue) or layout engines. Given the desktop-centric nature of this local lead tool, Streamlit provides a simple sidebar, data grids, wizard forms, and interactive feedback widgets.

---

## Backend: Why Python?
Python is the primary language because of its rich ecosystem for data engineering (Pandas), parsing/validation (phonenumbers), and browser automation (Selenium/Playwright). These components are critical for lead management and WhatsApp browser integrations.

---

## Database: Why SQLite?
SQLite is the active database engine because the app is designed to run locally on a user's machine. It requires zero setup, zero server maintenance, and stores all records in a single local database file (`./storage/app.db`). Using SQLAlchemy as the ORM layer keeps the codebase database-agnostic, meaning the project could easily migrate to PostgreSQL or MySQL in the future if cloud deployments are required.

---

## Campaign Isolation
Contacts are explicitly isolated by campaign (`contacts.campaign_id`). When a user uploads a CSV, those leads are associated exclusively with that campaign. This enables:
* Running separate outreach pipelines simultaneously.
* Having campaign-specific message jobs without cross-campaign interference.
* Preventing deletions in one campaign from impacting contact logs in another.

---

## Duplicate Handling

### Duplicate within the CSV
If the same phone number appears multiple times within the uploaded CSV file, only the first occurrence is treated as valid. Subsequent rows are flagged as `DUPLICATE`, skipped from importation, and logged as warnings.

### Duplicate within the Campaign
If a phone number matches a contact already imported into the database for the *same* campaign, the row is flagged as `EXISTING`, skipped from importation, and logged as a warning.

### Same Phone across Different Campaigns
Because campaigns are isolated, the same phone number can be imported into separate campaigns. This allows a business to target the same lead with different outreach campaigns (e.g. "Summer Offer" and "Winter Follow-up") without database conflicts.

---

## Messaging Connector Abstraction
All sending flows through one stable interface so the campaign engine never depends on a concrete transport.

* **Interface**: `MessagingConnector` (`app/messaging/base.py`) exposes `connect()`, `is_connected()`, `send_message(phone_number, message) → SendResult`, and `disconnect()`. `SendResult` carries `success`, `message_id`, and `error`.
* **Phase 6 — MockConnector** (`app/messaging/mock_connector.py`): deterministic fake transport that records every call and simulates per-phone/global failures. The entire campaign engine (Campaign → CSV → Template → Queue → Worker) works end-to-end against it, which is what the automated tests exercise.
* **Phase 8 — WhatsAppWebConnector** (`app/messaging/whatsapp_web_connector.py`): the only real transport; will launch a local browser instance, persist cookies/sessions locally, verify login status, and automate sending — behind the same interface. The worker and the rest of the app never touch the browser directly.
* **Future — WhatsAppApiConnector**: can replace the transport without changing the campaign engine.

## WhatsApp Connection

### Current Approach
WhatsApp Web automation using local browser sessions.

### Current API
None. The app does not utilize the official WhatsApp Business API. This avoids setup delays, cost-per-message fees, template approval cycles, and verification requirements, making it ideal for small businesses running local campaigns.

### Current Connector
The interface (`MessagingConnector`) and the `MockConnector` (Phase 6) are implemented. The real `WhatsAppWebConnector` is Phase 8 and will launch a local browser instance, persist cookies/sessions locally, verify login status, and automate the sending of personalized messages.

---

## AI Features
* **Current Implementation**: No AI features (e.g., automated response analysis, generative writing, categorization) exist in the current codebase. The project remains a deterministic campaign orchestration engine.
