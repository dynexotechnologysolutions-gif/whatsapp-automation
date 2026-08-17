WhatsApp Campaign Sender
V1 Project Architecture

Version: 1.0
Architecture Type: Local Desktop Web Application
UI: Streamlit
Language: Python
Database: SQLite
Lead Source: CSV
Primary Messaging Method: WhatsApp Web on user's own PC
Future Messaging Method: Official WhatsApp Business API
AI Features: None
Reply Reading: None
AI Notifications: None
CRM: None

1. Project Objective

Build a lightweight local application that allows a user to:

Create separate campaigns.
Import a CSV file for each campaign.
Select or create a message template.
Personalize messages using CSV fields.
Preview messages before sending.
Start a campaign.
Open/use a WhatsApp Web session on the user's own PC.
Send messages through the configured WhatsApp connector.
Track only the technical sending status.
Pause, resume, or stop a campaign.
Save campaign progress.
Resume safely after an application interruption.
Keep each campaign completely separate.

The application is not a CRM.

It does not need to understand customer conversations.

2. V1 Scope
Included
Streamlit dashboard
Campaign creation
Campaign separation
CSV import
CSV validation
Phone-number normalization
Duplicate detection
Message templates
Template variables
Message preview
Sending queue
Background worker
WhatsApp Web connector
Campaign progress
Pause
Resume
Stop
Failed-message tracking
Basic retry
Campaign logs
Campaign persistence
SQLite database
Local file storage
Settings
Future WhatsApp API connector interface
3. Explicitly Excluded

Do not implement these in V1:

AI reply analysis
AI reply notifications
Automatic reply generation
Reading WhatsApp conversations
CRM
Customer profiles
Lead scoring
Automatic follow-ups
Email automation
Instagram automation
Team accounts
Cloud deployment
Multi-user support
Advanced analytics
Contact scraping
4. Important WhatsApp Design Decision

The application must not couple the campaign engine directly to WhatsApp Web.

Instead:

Campaign Engine
      |
      v
Message Queue
      |
      v
Messaging Interface
      |
      +----------------------+
      |                      |
      v                      v
WhatsApp Web            WhatsApp API
V1                      Future

This is one of the most important architectural decisions in the project.

The campaign system should not know whether a message is being sent through WhatsApp Web or an API.

5. High-Level Architecture
┌──────────────────────────────────────────────┐
│                  STREAMLIT UI                │
│                                              │
│ Dashboard                                    │
│ Campaigns                                    │
│ Create Campaign                              │
│ CSV Import                                   │
│ Templates                                    │
│ Preview                                      │
│ Campaign Control                             │
│ Settings                                     │
└──────────────────────┬───────────────────────┘
                       │
                       ▼
┌──────────────────────────────────────────────┐
│              APPLICATION CORE                │
│                                              │
│ Campaign Manager                             │
│ CSV Manager                                  │
│ Template Manager                             │
│ Message Generator                            │
│ Campaign State Manager                       │
│ Sending Manager                              │
└──────────────────────┬───────────────────────┘
                       │
                       ▼
┌──────────────────────────────────────────────┐
│                MESSAGE QUEUE                 │
└──────────────────────┬───────────────────────┘
                       │
                       ▼
┌──────────────────────────────────────────────┐
│                 SEND WORKER                  │
└──────────────────────┬───────────────────────┘
                       │
                       ▼
┌──────────────────────────────────────────────┐
│              MESSAGING INTERFACE             │
│                                              │
│ WhatsAppWebConnector                        │
│ WhatsAppApiConnector (Future)               │
└──────────────────────┬───────────────────────┘
                       │
                       ▼
                WhatsApp Web
                 V1 / Local PC
6. Technology Stack
Core
Python 3.11+
UI
Streamlit
Data Processing
Pandas
Database
SQLite
ORM
SQLAlchemy
Validation
Pydantic
Configuration
python-dotenv
Logging
Python logging
Browser/WhatsApp Layer

The WhatsApp Web connector should be isolated behind an interface.

The exact browser automation implementation should be treated as a replaceable adapter rather than embedded throughout the application.

7. Project Structure
whatsapp-campaign-sender/
│
├── README.md
├── ARCHITECTURE.md
├── DEVELOPMENT.md
├── requirements.txt
├── .env.example
├── .gitignore
├── app.py
│
├── config/
│   ├── __init__.py
│   └── settings.py
│
├── ui/
│   ├── __init__.py
│   ├── dashboard.py
│   ├── campaigns.py
│   ├── create_campaign.py
│   ├── campaign_details.py
│   ├── templates.py
│   ├── preview.py
│   ├── settings.py
│   └── components/
│       ├── campaign_card.py
│       ├── progress_bar.py
│       ├── lead_table.py
│       └── status_badge.py
│
├── core/
│   ├── __init__.py
│   ├── campaign_manager.py
│   ├── csv_manager.py
│   ├── template_manager.py
│   ├── template_renderer.py
│   ├── message_generator.py
│   ├── sending_manager.py
│   ├── campaign_state.py
│   └── validators.py
│
├── worker/
│   ├── __init__.py
│   ├── campaign_worker.py
│   ├── message_queue.py
│   └── worker_state.py
│
├── messaging/
│   ├── __init__.py
│   ├── base_connector.py
│   ├── whatsapp_web_connector.py
│   └── whatsapp_api_connector.py
│
├── database/
│   ├── __init__.py
│   ├── database.py
│   ├── models.py
│   └── repositories/
│       ├── campaign_repository.py
│       ├── message_repository.py
│       └── template_repository.py
│
├── utils/
│   ├── __init__.py
│   ├── phone_utils.py
│   ├── file_utils.py
│   ├── logger.py
│   └── time_utils.py
│
├── storage/
│   ├── uploads/
│   ├── campaigns/
│   ├── templates/
│   ├── exports/
│   └── logs/
│
├── tests/
│   ├── test_campaign.py
│   ├── test_csv.py
│   ├── test_template.py
│   ├── test_message_generator.py
│   ├── test_queue.py
│   └── test_state.py
│
└── data/
    └── app.db
8. Application Architecture Layers

The application contains five major layers.

UI Layer
   ↓
Application/Core Layer
   ↓
Worker Layer
   ↓
Messaging Layer
   ↓
Persistence Layer
9. UI Layer

Streamlit is responsible only for:

Displaying information
Collecting user input
Calling application services
Displaying progress
Displaying errors
Displaying campaign state

Streamlit should NOT:

Directly manipulate SQLite everywhere
Directly send WhatsApp messages
Contain message queue logic
Contain campaign business logic
Contain browser automation
10. Application/Core Layer

This is the brain of the application.

Main modules:

campaign_manager.py
csv_manager.py
template_manager.py
template_renderer.py
message_generator.py
sending_manager.py
campaign_state.py
11. Campaign Manager

File:

core/campaign_manager.py

Responsibilities:

Create campaign
Load campaign
Update campaign
Delete campaign
Archive campaign
Start campaign
Pause campaign
Resume campaign
Stop campaign
Get campaign statistics

Example conceptual interface:

class CampaignManager:

    def create_campaign(self, name, category):
        pass

    def get_campaign(self, campaign_id):
        pass

    def start_campaign(self, campaign_id):
        pass

    def pause_campaign(self, campaign_id):
        pass

    def resume_campaign(self, campaign_id):
        pass

    def stop_campaign(self, campaign_id):
        pass
12. Campaign Concept

A campaign is an independent workspace.

Example:

Campaign 1
Fashion Stores Chennai
    |
    ├── fashion.csv
    ├── Website Outreach Template
    └── Sending State


Campaign 2
Restaurants Chennai
    |
    ├── restaurants.csv
    ├── Restaurant Website Template
    └── Sending State

Campaign 1 must never accidentally use Campaign 2's CSV.

13. Campaign States
DRAFT
  ↓
READY
  ↓
RUNNING
  ↓
PAUSED
  ↓
RUNNING
  ↓
COMPLETED

Alternative terminal states:

STOPPED
ARCHIVED
14. Campaign State Rules
DRAFT

Campaign has been created but is not ready.

READY

Campaign has:

Valid CSV
At least one valid contact
Message template
RUNNING

Worker is actively processing messages.

PAUSED

Worker must stop processing new messages.

STOPPED

Campaign has been manually stopped.

COMPLETED

All eligible messages have been processed.

15. CSV Manager

File:

core/csv_manager.py

Responsibilities:

Load CSV
Detect columns
Validate rows
Normalize phone numbers
Detect duplicates
Generate preview
Generate import summary
16. CSV Example
business_name,owner_name,phone,city,website,instagram
ABC Fashion,Ramesh,919876543210,Chennai,,@abcfashion
XYZ Boutique,Priya,919876543211,Chennai,https://example.com,@xyzboutique
Style Store,,919876543212,Chennai,,
17. Required CSV Fields

Required:

business_name
phone

Optional:

owner_name
city
website
instagram

The architecture should allow additional columns in future.

18. CSV Validation Flow
Upload CSV
    ↓
Read File
    ↓
Check File Format
    ↓
Check Required Columns
    ↓
Normalize Phone Numbers
    ↓
Check Empty Values
    ↓
Check Duplicate Numbers
    ↓
Generate Validation Result
    ↓
Preview
19. CSV Validation Result

Example:

CSV Validation

Total Rows:       500
Valid:            470
Duplicate:         20
Invalid Phone:     10

Status: READY

The application should NOT silently discard invalid rows.

The user should know how many rows were rejected.

20. Template Manager

File:

core/template_manager.py

Responsibilities:

Create template
Edit template
Delete template
List templates
Load template
Save template
21. Template Example
Hi {{owner_name}},

I came across {{business_name}} and noticed your business.

We help businesses build professional websites and
e-commerce stores.

Would you be interested in seeing some ideas?
22. Template Variables

Supported initially:

{{business_name}}
{{owner_name}}
{{phone}}
{{city}}
{{website}}
{{instagram}}
23. Template Rendering

Input:

Hi {{owner_name}},

We build websites for {{business_name}}.

Lead:

owner_name = Ramesh
business_name = ABC Fashion

Output:

Hi Ramesh,

We build websites for ABC Fashion.
24. Missing Variables

If:

owner_name = ""

the system must not output:

Hi {{owner_name}}

It should use a safe fallback.

For example:

Hi there,

The fallback rules should be centralized in:

core/template_renderer.py
25. Message Generator

File:

core/message_generator.py

Responsibilities:

CSV row
   +
Template
   ↓
Rendered message

Example:

message = message_generator.render(
    template,
    contact
)

The message generator should have no knowledge of WhatsApp.

26. Preview System

Before starting a campaign:

Campaign
   ↓
Select first 5 valid rows
   ↓
Render templates
   ↓
Show actual messages

Example UI:

Message 1

Hi Ramesh,

I came across ABC Fashion...

----------------------------

Message 2

Hi Priya,

I came across XYZ Boutique...

User must explicitly start the campaign after preview.

27. Message Queue

File:

worker/message_queue.py

The queue stores pending message jobs.

Conceptual job:

MessageJob

id
campaign_id
row_number
phone
message
status
attempts
created_at
processed_at
error
28. Message States
PENDING
   ↓
QUEUED
   ↓
SENDING
   ↓
SENT

Failure:

SENDING
   ↓
FAILED

Skipped:

PENDING
   ↓
SKIPPED
29. Sending Manager

File:

core/sending_manager.py

Responsibilities:

Prepare campaign
Generate message jobs
Start worker
Pause worker
Resume worker
Stop worker
Calculate progress
Handle retry

It should not contain browser-specific WhatsApp code.

30. Worker

File:

worker/campaign_worker.py

Worker responsibility:

Get next message
      ↓
Check campaign state
      ↓
Send through connector
      ↓
Save result
      ↓
Process next message
31. Worker Loop

Conceptually:

while campaign_is_running:

    job = queue.get_next()

    if not job:
        break

    if campaign_is_paused():
        wait()

    if campaign_is_stopped():
        break

    result = connector.send_message(
        job.phone,
        job.message
    )

    save_result(result)

The actual WhatsApp implementation must remain inside the connector.

32. Messaging Abstraction

File:

messaging/base_connector.py

Define a common interface.

Conceptually:

class MessagingConnector:

    def connect(self):
        raise NotImplementedError

    def send_message(self, phone, message):
        raise NotImplementedError

    def disconnect(self):
        raise NotImplementedError

    def is_connected(self):
        raise NotImplementedError
33. WhatsApp Web Connector

File:

messaging/whatsapp_web_connector.py

V1 implementation.

Responsibilities:

Establish the local WhatsApp Web session
Check connection state
Send a message through the selected supported local browser/session mechanism
Return success/failure
Report errors

The rest of the application must never directly interact with the browser.

34. Future WhatsApp API Connector

File:

messaging/whatsapp_api_connector.py

Future architecture:

Campaign Worker
      ↓
MessagingConnector
      ↓
WhatsAppApiConnector
      ↓
WhatsApp Business Platform

The campaign engine does not need to change.

35. Connector Selection

Configuration:

MESSAGING_PROVIDER=whatsapp_web

Future:

MESSAGING_PROVIDER=whatsapp_api

Factory:

MessagingFactory
       |
       +---- whatsapp_web
       |
       +---- whatsapp_api
36. Local PC Architecture

V1 runs entirely on the user's computer.

┌─────────────────────────────────────┐
│              YOUR PC                │
│                                     │
│  Streamlit                          │
│      │                              │
│      ▼                              │
│  Campaign Engine                    │
│      │                              │
│      ▼                              │
│  Worker                             │
│      │                              │
│      ▼                              │
│  WhatsApp Web Connector             │
│      │                              │
│      ▼                              │
│  Browser Session                    │
│      │                              │
│      ▼                              │
│  WhatsApp Web                       │
│                                     │
│  SQLite                             │
│                                     │
└─────────────────────────────────────┘

No external backend server is required for V1.

37. WhatsApp Web Session

The connector should use a persistent local browser profile/session where appropriate.

Conceptually:

storage/
└── whatsapp_session/

This allows the local application to preserve its authenticated browser session rather than requiring the user to authenticate every time, subject to WhatsApp's behavior and policies.

The session directory must never be uploaded to GitHub.

Add:

storage/whatsapp_session/

to .gitignore.

38. Browser Lifecycle

The connector should have clear lifecycle states:

DISCONNECTED
     ↓
STARTING
     ↓
WAITING_FOR_AUTH
     ↓
CONNECTED
     ↓
SENDING
     ↓
CONNECTED

Errors:

CONNECTED
    ↓
CONNECTION_ERROR
39. Connection UI

The Streamlit settings page should display:

WhatsApp Connection

Status: DISCONNECTED

[ CONNECT WHATSAPP ]

After connection:

Status: CONNECTED

[ DISCONNECT ]

The UI should never expose session files or authentication secrets.

40. Sending Flow

Complete V1 flow:

User
 ↓
Create Campaign
 ↓
Upload CSV
 ↓
Validate CSV
 ↓
Select Template
 ↓
Preview
 ↓
Confirm
 ↓
Connect WhatsApp
 ↓
Start Campaign
 ↓
Message Queue
 ↓
Worker
 ↓
WhatsApp Connector
 ↓
WhatsApp Web
 ↓
Recipient
 ↓
Return Result
 ↓
Save Result
 ↓
Update Progress
41. Campaign Storage

Each campaign should have a local directory:

storage/campaigns/

└── campaign_001/
    ├── campaign.json
    ├── contacts.csv
    ├── state.json
    ├── messages.jsonl
    └── logs/

However, SQLite should be the primary source of state once the project is stable.

The campaign directory is mainly for imported files and exports.

42. SQLite Database

Database:

data/app.db

The database stores application state.

43. Campaign Table
campaigns

id
name
category
description
csv_filename
template_id
status
total_count
sent_count
failed_count
skipped_count
created_at
started_at
completed_at
updated_at
44. Message Table
messages

id
campaign_id
row_number
phone
message
status
attempts
error
created_at
sent_at

This is not a CRM lead table.

It exists only to remember what the sender has processed.

45. Template Table
templates

id
name
content
category
created_at
updated_at
46. Why Keep Message Records?

Even though you don't want lead tracking, the application needs minimal technical state.

For example:

Campaign: Fashion
Total: 300

Sent: 200
Failed: 3
Pending: 97

Without storing message state, the application cannot safely pause/resume or recover from a crash.

This is sending-state tracking, not CRM lead tracking.

47. Pause Architecture

User clicks:

PAUSE

Application:

campaign.status = PAUSED

Worker:

Check state
    ↓
PAUSED
    ↓
Do not send another message

Already processed messages remain unchanged.

48. Resume Architecture
PAUSED
   ↓
RESUME
   ↓
RUNNING
   ↓
Worker continues

Only messages with:

PENDING
QUEUED

should continue.

49. Stop Architecture
RUNNING
   ↓
STOP
   ↓
STOPPED

Pending jobs should become:

CANCELLED

The application must not automatically restart a manually stopped campaign.

50. Crash Recovery

Example:

Total = 300

Sent = 150

Application crashes

On restart:

Load campaign
      ↓
Find unfinished jobs
      ↓
Check state
      ↓
Continue remaining jobs

The system must not simply restart from row 1.

51. Duplicate Protection

Before sending a message:

Check message status
        ↓
Already SENT?
      /    \
    YES     NO
     |       |
    SKIP    SEND

This prevents accidental duplicate sends after a restart.

52. Retry

Configuration:

MAX_RETRIES=2

Example:

Attempt 1 → FAILED
Attempt 2 → FAILED

Then:

FAILED

Do not retry forever.

53. Sending Pacing

The sender should have configurable pacing.

Example:

Minimum interval
Maximum interval

The worker waits between operations according to the configured pacing.

These settings must not be designed to evade WhatsApp enforcement, detection, or messaging limits.

54. Dashboard

Main page:

============================================
          WhatsApp Campaign Sender
============================================

Campaigns                     [+ NEW]

--------------------------------------------

Fashion Stores
320 contacts
READY

Restaurants
150 contacts
COMPLETED

Textile Stores
500 contacts
DRAFT

--------------------------------------------
55. Create Campaign Page
Create Campaign

Campaign Name:
[ Fashion Stores Chennai ]

Category:
[ Fashion ]

Description:
[ Website outreach ]

[ CREATE CAMPAIGN ]
56. CSV Import Page
Import Contacts

Campaign:
Fashion Stores Chennai

[ Upload CSV ]

File:
fashion_stores.csv

Rows:
320

Valid:
310

Invalid:
5

Duplicates:
5

[ CONTINUE ]
57. Template Page
Select Template

Website Outreach V1
Website Outreach V2
E-commerce Outreach

[ Create New Template ]
58. Preview Page
Campaign Preview

Total Messages: 310

-----------------------------------

1 / 310

Hi Ramesh,

I came across ABC Fashion...

-----------------------------------

2 / 310

Hi Priya,

I came across XYZ Boutique...

-----------------------------------

[ BACK ]

[ START CAMPAIGN ]
59. Campaign Running Page
Fashion Stores Chennai

Status: RUNNING

████████████████░░░░

Total       310
Sent        220
Pending      85
Failed        5

[ PAUSE ]
[ STOP ]

Recent Activity

10:31  ABC Fashion       SENT
10:32  XYZ Boutique      SENT
10:33  Style Store       FAILED
60. Settings Page
Settings

Messaging Provider
[ WhatsApp Web ]

Send Pacing
[ Configurable ]

Maximum Retries
[ 2 ]

Country Code
[ +91 ]

Session
[ Connected ]

[ Test Connection ]
61. Logging

Log files:

storage/logs/app.log
storage/logs/campaign_001.log

Events:

CAMPAIGN_CREATED
CSV_IMPORTED
CSV_VALIDATED
TEMPLATE_SELECTED
CAMPAIGN_STARTED
MESSAGE_QUEUED
MESSAGE_SENT
MESSAGE_FAILED
CAMPAIGN_PAUSED
CAMPAIGN_RESUMED
CAMPAIGN_STOPPED
CAMPAIGN_COMPLETED
62. Error Handling

Errors must be categorized.

CSV_ERROR
VALIDATION_ERROR
TEMPLATE_ERROR
CONNECTION_ERROR
MESSAGE_ERROR
DATABASE_ERROR
WORKER_ERROR
UNKNOWN_ERROR

Example UI:

Unable to connect to WhatsApp.

Please check the WhatsApp Web session
and try again.

Internal log:

CONNECTION_ERROR
timestamp=...
details=...

Do not expose sensitive session information.

63. Security

Because this is a local application:

Keep database local.
Keep WhatsApp session local.
Keep .env local.
Never commit session data.
Never commit API tokens.
Validate uploaded CSV files.
Limit uploaded file size.
Do not execute CSV content.
Sanitize filenames.
Restrict storage paths.
64. .gitignore

Must include:

.env
data/app.db

storage/uploads/*
storage/exports/*
storage/logs/*
storage/whatsapp_session/*

__pycache__/
.pytest_cache/
.streamlit/secrets.toml
65. Configuration

.env.example:

APP_NAME=WhatsApp Campaign Sender

DATABASE_URL=sqlite:///data/app.db

MESSAGING_PROVIDER=whatsapp_web

MAX_RETRIES=2

MIN_SEND_INTERVAL=30
MAX_SEND_INTERVAL=90

DEFAULT_COUNTRY_CODE=91

Future:

MESSAGING_PROVIDER=whatsapp_api
66. Streamlit State

Do not use st.session_state as the permanent source of campaign state.

Bad:

Streamlit session
      ↓
Campaign state

Correct:

Streamlit
      ↓
Campaign Manager
      ↓
SQLite

Streamlit session state should only hold temporary UI state.

67. Background Worker and Streamlit

The worker must be independent from the Streamlit UI lifecycle.

Conceptually:

Streamlit Process
       |
       +---- UI
       |
       +---- Start Worker
                    |
                    v
              Worker Thread/Process
                    |
                    v
              Campaign Engine
                    |
                    v
              WhatsApp Connector

The exact worker mechanism should be selected carefully because Streamlit reruns scripts when widgets change.

The worker must not depend on a single Streamlit script execution remaining alive.

68. Recommended V1 Worker Design

For the first local application:

Streamlit
    |
    v
Worker Manager
    |
    v
Background Thread
    |
    v
Campaign Worker

Use thread-safe communication for:

Start
Pause
Resume
Stop
Status

SQLite remains the persistent source of truth.

69. Thread Communication

Conceptually:

Main Streamlit Process

worker_control:
    RUN
    PAUSE
    STOP

Worker:

while True:

    check_control_state()

    if PAUSE:
        wait()

    if STOP:
        exit()

    process_next_job()
70. UI Refresh

Streamlit should periodically refresh campaign state.

Streamlit
    ↓
Read SQLite
    ↓
Show progress

The UI should never calculate sending progress from its own memory.

71. Message Result

Success:

status = SENT
sent_at = timestamp
error = null

Failure:

status = FAILED
error = "..."

Pending:

status = PENDING
72. Campaign Completion

Campaign becomes:

COMPLETED

when:

PENDING = 0
QUEUED = 0
SENDING = 0

Example:

Total:      310
Sent:       300
Failed:      10
Pending:      0

Status:
COMPLETED
73. Future API Migration

V1:

Campaign Worker
      ↓
WhatsAppWebConnector
      ↓
WhatsApp Web

V2:

Campaign Worker
      ↓
WhatsAppApiConnector
      ↓
Official WhatsApp Business Platform

The following components remain unchanged:

Campaign Manager
CSV Manager
Template Manager
Message Generator
Database
Worker
Dashboard
Analytics

Only the messaging connector changes.

74. Connector Interface

The interface should remain stable:

class MessagingConnector:

    def connect(self):
        ...

    def is_connected(self):
        ...

    def send_message(self, phone, message):
        ...

    def disconnect(self):
        ...

Future implementation:

WhatsAppWebConnector
WhatsAppApiConnector

Both implement the same interface.

75. Development Phases
Phase 1 — Foundation

Build:

Project structure
Settings
Logging
SQLite
SQLAlchemy
Phase 2 — Campaign System

Build:

Create campaign
List campaigns
Open campaign
Delete campaign
Campaign status
Phase 3 — CSV System

Build:

Upload
Read
Validate
Normalize
Duplicate detection
Preview
Phase 4 — Template System

Build:

Create template
Edit template
Delete template
Variable rendering
Preview
Phase 5 — Sending Engine

Build:

Message generation
Queue
Worker
Pause
Resume
Stop
Retry
Progress
Phase 6 — WhatsApp Connector

Build:

Connector interface
Local WhatsApp Web connector
Connection status
Sending result
Error handling

The WhatsApp connector should be tested independently before connecting it to the complete campaign system.

Phase 7 — UI

Build:

Dashboard
Campaign page
Create campaign wizard
CSV import
Template selection
Preview
Sending screen
Settings
Phase 8 — Recovery

Test:

Application restart
Worker crash
Network failure
Failed message
Pause
Resume
Stop
Duplicate prevention
76. Testing Strategy
Unit Tests
test_campaign_creation
test_campaign_status
test_csv_validation
test_phone_normalization
test_duplicate_detection
test_template_rendering
test_missing_variables
test_message_generation
test_queue
test_pause
test_resume
test_stop
77. Integration Tests

Test:

CSV
 ↓
Campaign
 ↓
Template
 ↓
Message generation
 ↓
Queue
 ↓
Worker
 ↓
Connector
 ↓
Result
 ↓
SQLite

Use a mock connector for automated tests.

Do not use a real WhatsApp account in automated tests.

78. Mock Connector

Create:

messaging/mock_connector.py

Example:

class MockConnector:

    def connect(self):
        return True

    def send_message(self, phone, message):
        return {
            "success": True,
            "message_id": "mock-id"
        }

    def disconnect(self):
        pass

This lets you test the entire campaign engine without actually sending messages.

79. Development Order

The AI coding agent should implement in this exact order:

1. Project skeleton

2. Configuration

3. Logging

4. SQLite database

5. SQLAlchemy models

6. Campaign repository

7. Campaign manager

8. CSV manager

9. CSV validation

10. Template manager

11. Template renderer

12. Message generator

13. Message queue

14. Campaign worker

15. Mock connector

16. Sending manager

17. Pause/Resume/Stop

18. Streamlit dashboard

19. Campaign UI

20. CSV UI

21. Template UI

22. Preview UI

23. Sending UI

24. WhatsApp Web connector

25. Error handling

26. Recovery

27. Testing

28. Packaging
80. AI Vibe Coding Rules

Every AI coding agent must follow these rules.

Rule 1

Read ARCHITECTURE.md before modifying the project.

Rule 2

Do not rewrite the entire project when implementing one feature.

Rule 3

Implement one module at a time.

Rule 4

Do not put WhatsApp code inside Streamlit pages.

Rule 5

Do not put database queries directly inside UI components.

Rule 6

Do not put template rendering inside the worker.

Rule 7

Do not put campaign logic inside the WhatsApp connector.

Rule 8

Do not remove existing functionality unless explicitly instructed.

Rule 9

Do not introduce unnecessary frameworks.

Rule 10

Do not hard-code credentials.

Rule 11

Write tests for core business logic.

Rule 12

Use the mock connector during development.

Rule 13

Keep WhatsApp Web integration isolated.

Rule 14

Do not implement AI features unless explicitly requested.

Rule 15

Do not implement reply reading unless explicitly requested.

Rule 16

Do not implement CRM functionality unless explicitly requested.

81. AI Agent Feature Development Format

When asking an AI coding agent to implement a feature, use:

TASK:
Implement CSV validation.

CONTEXT:
Read ARCHITECTURE.md first.

REQUIREMENTS:
1. Validate required columns.
2. Validate phone numbers.
3. Detect duplicate phone numbers.
4. Return validation summary.
5. Do not modify campaign logic.

FILES:
core/csv_manager.py
core/validators.py
tests/test_csv.py

ACCEPTANCE CRITERIA:
- Valid CSV is accepted.
- Invalid CSV returns useful errors.
- Duplicate numbers are detected.
- Tests pass.

This prevents the AI from changing unrelated parts of the project.

82. Definition of Done

V1 is complete when the user can:

[✓] Open application

[✓] Create campaign

[✓] Import CSV

[✓] Validate CSV

[✓] Select template

[✓] Personalize messages

[✓] Preview messages

[✓] Connect WhatsApp Web

[✓] Start campaign

[✓] Worker processes messages

[✓] See progress

[✓] Pause campaign

[✓] Resume campaign

[✓] Stop campaign

[✓] See sent count

[✓] See failed count

[✓] Retry supported failures

[✓] Restart application safely

[✓] Continue campaign state

[✓] Separate campaigns

[✓] View logs

[✓] No AI

[✓] No reply reading

[✓] No CRM
83. Final Architecture
                         USER
                           │
                           ▼
                  ┌─────────────────┐
                  │    Streamlit    │
                  │       UI        │
                  └────────┬────────┘
                           │
                           ▼
                  ┌─────────────────┐
                  │ CampaignManager │
                  └────────┬────────┘
                           │
          ┌────────────────┼────────────────┐
          │                │                │
          ▼                ▼                ▼
    CSV Manager      Template Manager   State Manager
          │                │                │
          └────────────────┼────────────────┘
                           │
                           ▼
                  ┌─────────────────┐
                  │ MessageGenerator│
                  └────────┬────────┘
                           │
                           ▼
                  ┌─────────────────┐
                  │  Message Queue  │
                  └────────┬────────┘
                           │
                           ▼
                  ┌─────────────────┐
                  │ Campaign Worker │
                  └────────┬────────┘
                           │
                           ▼
                ┌──────────────────────┐
                │ MessagingConnector   │
                └──────────┬───────────┘
                           │
                  ┌────────┴─────────┐
                  │                  │
                  ▼                  ▼
          WhatsApp Web          WhatsApp API
              V1                  Future
                  │
                  ▼
          Recipient's WhatsApp

                           │
                           ▼
                     SQLite Database
                           │
                           ▼
                    Campaign Status
                           │
                           ▼
                     Streamlit UI
84. Core Principle

The entire project can be summarized as:

CSV
 ↓
Campaign
 ↓
Template
 ↓
Personalized Messages
 ↓
Queue
 ↓
Worker
 ↓
Messaging Connector
 ↓
WhatsApp
 ↓
Result
 ↓
SQLite
 ↓
Dashboard

The Campaign Engine does not care about WhatsApp.

The WhatsApp Connector does not care about campaigns.

The Streamlit UI does not perform sending itself.

The SQLite database is the persistent source of truth.

This separation gives you a small, fast V1 while keeping the architecture ready for a future WhatsAppApiConnector.