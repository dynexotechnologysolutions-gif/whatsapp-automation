WhatsApp Campaign Sender
UI/UX Flow Document

Version: 1.0
UI Framework: Streamlit
Application Type: Local desktop web application
Primary User: Business owner / freelancer / agency operator
Primary Goal: Create campaigns, import CSV contacts, create/select a message, preview it, and run the campaign through the configured WhatsApp connector.

1. UX Principles

The application must follow these principles:

Simple
Fast
Minimal clicks
Campaign-focused
No unnecessary CRM features
Clear campaign status
Clear sending progress
Prevent accidental campaign starts
Show errors clearly
Keep technical complexity hidden from the user

The application should feel like a simple campaign control panel, not a CRM.

2. Main User Journey

The primary journey is:

Dashboard
    ↓
Create Campaign
    ↓
Import CSV
    ↓
Validate CSV
    ↓
Select/Create Template
    ↓
Preview Messages
    ↓
Campaign Review
    ↓
Connect WhatsApp
    ↓
Start Campaign
    ↓
Campaign Running
    ↓
Campaign Completed
3. Global Application Layout

Use a consistent application shell.

┌─────────────────────────────────────────────────────┐
│ WhatsApp Campaign Sender                 ● Connected │
├───────────────┬─────────────────────────────────────┤
│               │                                     │
│ Dashboard     │                                     │
│ Campaigns     │            MAIN CONTENT             │
│ Templates     │                                     │
│ Settings      │                                     │
│               │                                     │
│               │                                     │
│               │                                     │
├───────────────┴─────────────────────────────────────┤
│ Status: Ready                         Version 1.0    │
└─────────────────────────────────────────────────────┘

For Streamlit, the sidebar can be used as the main navigation.

4. Sidebar Navigation

Navigation items:

Dashboard
Campaigns
Templates
Settings

Optional:

Help

Do not add:

CRM
Leads
Customers
AI
Analytics
Inbox
Follow-ups

These are outside V1.

5. Global Header

Every page should have:

Page Title
Short description

WhatsApp Status

Example:

Campaigns

Create and manage your messaging campaigns.

● WhatsApp Connected

Connection states:

● Connected
○ Disconnected
⚠ Connection Error
6. Dashboard
Purpose

The dashboard provides an overview of campaigns.

It should immediately answer:

What campaigns exist?
Which campaign is running?
How many contacts?
What is the current status?
Can I create a new campaign?
Dashboard Layout
┌─────────────────────────────────────────────┐
│ Dashboard                                   │
│ Manage your WhatsApp campaigns              │
│                                             │
│                              [+ New Campaign]│
├─────────────────────────────────────────────┤
│                                             │
│ ┌────────────┐ ┌────────────┐ ┌────────────┐│
│ │ Campaigns  │ │ Running    │ │ Completed  ││
│ │    12      │ │     1      │ │     8      ││
│ └────────────┘ └────────────┘ └────────────┘│
│                                             │
├─────────────────────────────────────────────┤
│ Recent Campaigns                            │
│                                             │
│ Fashion Stores      320 contacts   RUNNING  │
│ Restaurants         150 contacts   READY    │
│ Textile Stores      500 contacts   DRAFT    │
│                                             │
└─────────────────────────────────────────────┘
7. Dashboard Metrics

Show only useful metrics:

Total Campaigns
Running Campaigns
Completed Campaigns

Do not show:

Revenue
Conversion
Lead score
Customer lifetime value
AI score
8. Campaign Card

Each campaign card should show:

Campaign Name
Category
Contact Count
Status
Last Updated
Action

Example:

┌──────────────────────────────────────┐
│ Fashion Stores                       │
│ Fashion • 320 contacts               │
│                                      │
│ ● READY                              │
│ Updated 10 minutes ago               │
│                                      │
│ [Open Campaign]                      │
└──────────────────────────────────────┘
9. Campaign Status Colors

Use semantic colors consistently.

DRAFT       → neutral
READY       → informational
RUNNING     → active
PAUSED      → warning
COMPLETED   → success
STOPPED     → neutral/warning
ERROR       → error

Do not rely only on color.

Always show the status text.

10. Campaign List Page

Page:

Campaigns

Layout:

Campaigns

[+ New Campaign]

Search campaigns...

------------------------------------------------

Campaign              Contacts       Status

Fashion Stores        320            READY
Restaurants            150            COMPLETED
Textile Stores         500            DRAFT
Jewellery Stores       210            PAUSED

Clicking a campaign opens its detail page.

11. Create Campaign Flow

Button:

+ New Campaign

opens a wizard.

The wizard contains:

Step 1 → Campaign Details
Step 2 → Import CSV
Step 3 → Message
Step 4 → Preview
Step 5 → Review

Show progress at the top.

1 Details ── 2 CSV ── 3 Message ── 4 Preview ── 5 Review
12. Step 1 — Campaign Details

Fields:

Campaign Name *
Category
Description

Example:

Campaign Name:
[ Fashion Stores Chennai ]

Category:
[ Fashion ]

Description:
[ Website outreach campaign ]

Buttons:

[ Cancel ]       [ Continue ]

Validation:

Campaign name required
Campaign name cannot be only whitespace
Duplicate campaign names should show a warning
13. Step 2 — Import CSV

Page:

Import Contacts

Show:

Upload your CSV file containing campaign contacts.

Upload component:

┌───────────────────────────────────────┐
│                                       │
│       Drag and drop CSV here          │
│                                       │
│          [ Browse Files ]             │
│                                       │
└───────────────────────────────────────┘
14. CSV Validation

After upload:

CSV Validation

File:
fashion_stores.csv

Total Rows       320
Valid Rows       310
Invalid Rows       5
Duplicates         5

Show validation details.

Example:

✓ 310 valid contacts
⚠ 5 duplicate phone numbers
⚠ 5 invalid phone numbers

The user must be able to inspect invalid rows.

15. CSV Preview

Show a table:

Business Name     Owner       Phone          City

ABC Fashion       Ramesh      +91...         Chennai
XYZ Boutique      Priya       +91...         Chennai
Style Store       —           +91...         Chennai

Allow horizontal scrolling for additional CSV columns.

Do not display unnecessary technical metadata.

16. CSV Import Rules

Required:

business_name
phone

Optional:

owner_name
city
website
instagram

Unknown columns should be preserved.

Example:

category
email
notes

can still be available as template variables.

17. Step 3 — Message

Page title:

Choose Message

Two options:

Existing Template

[ Website Outreach V1 ▼ ]

or:

Create New Template
18. Template Editor

Layout:

Message Template

Template Name:
[ Website Outreach V1 ]

Message:

┌─────────────────────────────────────────┐
│ Hi {{owner_name}},                      │
│                                         │
│ I came across {{business_name}}...      │
│                                         │
│ Would you be interested in learning     │
│ more?                                   │
└─────────────────────────────────────────┘

Available Variables:

{{business_name}}
{{owner_name}}
{{phone}}
{{city}}
{{website}}
{{instagram}}

Variables should be easy to copy/use.

19. Template Preview

Show a live example:

Preview

Hi Ramesh,

I came across ABC Fashion...

Would you be interested in learning more?

The preview should use a real sample row from the imported CSV.

20. Template Validation

Before continuing:

Check:

Unknown variables
Missing values
Empty message
Excessively long message

Example:

⚠ {{owner}} is not available in this CSV.

The user must fix the issue before continuing.

21. Step 4 — Message Preview

This is an important safety screen.

Show:

Message Preview

You are about to send:

310 messages

Template:
Website Outreach V1

Then show several real rendered messages.

Example:

──────────────────────────────

Message 1

Hi Ramesh,

I came across ABC Fashion...

──────────────────────────────

Message 2

Hi Priya,

I came across XYZ Boutique...

──────────────────────────────

Button:

[ Back ]       [ Continue to Review ]
22. Step 5 — Campaign Review

Show a final summary.

Campaign Review

Campaign:
Fashion Stores Chennai

Contacts:
310 valid contacts

Template:
Website Outreach V1

WhatsApp:
● Connected

Status:
READY

Then show:

Before starting, verify that:

✓ Correct campaign
✓ Correct CSV
✓ Correct message
✓ Correct WhatsApp connection

Primary button:

[ START CAMPAIGN ]
23. Start Confirmation

Clicking Start should show a confirmation.

Start Campaign?

You are about to start:

Fashion Stores Chennai

310 messages will be processed.

[ Cancel ]     [ Start Campaign ]

The confirmation should prevent accidental clicks.

24. Campaign Detail Page

For a READY campaign:

Fashion Stores Chennai

● READY

310 Contacts

Template:
Website Outreach V1

WhatsApp:
● Connected

[ Start Campaign ]
25. Running Campaign UI

Once started, change the page into a monitoring dashboard.

Fashion Stores Chennai

● RUNNING

Progress

████████████████░░░░░░ 72%

224 / 310 processed

Sent       220
Failed       4
Pending     86

Controls:

[ PAUSE ]
[ STOP ]
26. Live Activity

Show recent activity:

Recent Activity

✓ ABC Fashion        SENT
✓ XYZ Boutique       SENT
✕ Style Store        FAILED
✓ Trend Boutique     SENT

Only show a limited number of recent items.

Example:

Last 10 events

Do not turn this into a CRM timeline.

27. Pause Flow

When user clicks:

PAUSE

show:

Pause Campaign?

The campaign will stop processing new messages.

[ Cancel ]     [ Pause ]

After confirmation:

● PAUSED

224 / 310 processed

[ RESUME ]
[ STOP ]
28. Resume Flow

Click:

RESUME

Campaign returns to:

● RUNNING

Worker continues from pending messages.

29. Stop Flow

Click:

STOP

Show:

Stop Campaign?

Pending messages will not be processed.

This action cannot automatically resume the campaign.

[ Cancel ]     [ Stop Campaign ]

After stopping:

● STOPPED

224 / 310 processed

[ View Results ]
30. Completed Campaign

When all jobs are processed:

Fashion Stores Chennai

✓ COMPLETED

Total       310
Sent        300
Failed       10

Started:
10:30 AM

Completed:
11:20 AM

Actions:

[ View Results ]
[ Duplicate Campaign ]

Do not automatically resend.

31. Failed Messages

Completed campaign:

Results

Sent:
300

Failed:
10

Show failed messages in a simple table:

Business       Phone          Status       Error

ABC Fashion    +91...         SENT         —
Style Store    +91...         FAILED       Connection error

Allow:

[ Retry Failed ]

Only if technically supported by the campaign state.

32. Retry Confirmation
Retry Failed Messages?

10 failed messages will be queued again.

[ Cancel ]     [ Retry ]
33. Templates Page

Navigation:

Templates

Layout:

Message Templates

[+ New Template]

-----------------------------------------

Website Outreach V1
Website outreach message

[ Edit ] [ Delete ]

-----------------------------------------

Website Outreach V2
Short website message

[ Edit ] [ Delete ]
34. Delete Template

Confirmation:

Delete Template?

This will remove the template from your template library.

Existing campaigns using this template will keep
their saved message configuration.

[ Cancel ] [ Delete ]
35. Settings Page

Sections:

WhatsApp Connection
Sending Settings
Application Settings
36. WhatsApp Connection
WhatsApp Connection

Provider:
WhatsApp Web

Status:
● Connected

[ Test Connection ]

[ Disconnect ]

When disconnected:

○ Disconnected

[ Connect WhatsApp ]
37. Connection Error
⚠ WhatsApp Connection Error

The application could not connect to WhatsApp.

Check your local WhatsApp Web session.

[ Retry Connection ]

Do not show technical stack traces in the main UI.

38. Sending Settings

Keep settings simple.

Sending Settings

Default Country Code
[ +91 ]

Maximum Retries
[ 2 ]

Message Pacing
[ Configured ]

[ Save Settings ]

Avoid exposing unnecessary technical controls to normal users.

39. Empty States
No Campaigns
No campaigns yet.

Create your first campaign to get started.

[ + Create Campaign ]
No Templates
No message templates yet.

Create a template to use in your campaigns.

[ + Create Template ]
No CSV
No CSV uploaded.

Upload a CSV to continue.
40. Error UX

Errors should be:

Short
Clear
Actionable

Bad:

RuntimeError: NoneType object...

Good:

Unable to read the CSV file.

Please check that the file is a valid CSV and try again.
41. Loading States

Use loading indicators for:

CSV validation
Template processing
WhatsApp connection
Campaign initialization

Example:

Validating CSV...

Please wait.

Do not make the user think the application has frozen.

42. Dangerous Actions

Actions requiring confirmation:

Delete campaign
Delete template
Stop campaign
Start campaign
Retry failed messages
Disconnect WhatsApp

Do not require confirmation for:

Open campaign
Preview
Edit template
View results
43. Campaign Wizard Rules

The user cannot skip required steps.

Details
   ↓
CSV
   ↓
Message
   ↓
Preview
   ↓
Review

Examples:

Cannot continue from CSV if:

No valid contacts

Cannot continue from Message if:

Message is empty

Cannot start if:

WhatsApp is disconnected
44. Navigation Rules

If the campaign is running and the user navigates away:

Show a persistent indication:

● Campaign Running

The worker must continue independently of the page currently being displayed.

When the user returns to the campaign page, the UI reads the current state from the database.

45. Browser Refresh

Refreshing Streamlit must NOT:

Start the campaign again
Duplicate messages
Reset progress
Delete campaign state

After refresh:

Read SQLite
   ↓
Load current campaign state
   ↓
Display current progress
46. Responsive Design

Although this is a desktop-first application:

Use wide Streamlit layout.
Tables should scroll horizontally.
Keep primary actions visible.
Avoid extremely wide forms.
Use columns only where they improve readability.

Primary target:

Desktop / Laptop
47. Visual Hierarchy

Every page should have:

Page Title
↓
Description
↓
Primary Action
↓
Main Content
↓
Secondary Information

Primary button examples:

Create Campaign
Continue
Start Campaign
Resume

Danger buttons:

Stop
Delete

should be visually distinct.

48. UX Anti-Patterns

Do NOT:

Put all controls on one page.
Show raw database IDs.
Show technical errors by default.
Require users to understand queues.
Require users to understand workers.
Show internal connector architecture.
Show JSON configuration in normal UI.
Mix campaign configuration and settings.
Automatically start campaigns.
Automatically resend failed messages.
Automatically read replies.
49. Complete User Flow
                    ┌──────────────┐
                    │  Dashboard   │
                    └──────┬───────┘
                           │
                    + New Campaign
                           │
                           ▼
                ┌────────────────────┐
                │ Campaign Details   │
                └─────────┬──────────┘
                          │
                       Continue
                          │
                          ▼
                ┌────────────────────┐
                │     Import CSV     │
                └─────────┬──────────┘
                          │
                       Validate
                          │
                          ▼
                ┌────────────────────┐
                │  Choose Message    │
                └─────────┬──────────┘
                          │
                       Preview
                          │
                          ▼
                ┌────────────────────┐
                │  Campaign Review   │
                └─────────┬──────────┘
                          │
                    Start Campaign
                          │
                          ▼
                ┌────────────────────┐
                │  Campaign Running  │
                └─────────┬──────────┘
                          │
                ┌─────────┼─────────┐
                │         │         │
              Pause      Stop    Complete
                │         │         │
                ▼         ▼         ▼
             Paused    Stopped   Results
                │
              Resume
                │
                └──────────────► Running
50. Final UX Goal

The user should be able to understand the entire application without knowing:

Python
Streamlit
SQLite
Workers
Queues
APIs
Browser automation
Database architecture

The UI should communicate only:

Campaign
Contacts
Message
WhatsApp Connection
Progress
Result

That is the complete V1 UX.