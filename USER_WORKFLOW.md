# USER_WORKFLOW

## Campaign Setup Workflow (Wizard)
This diagram illustrates the step-by-step user journey implemented in the creation wizard:

```
[Dashboard]
     │
     ▼
[Campaigns Page] ──(Click "+ Create Campaign")
     │
     ▼
[1. Campaign Details] ──(Input name, category, description)
     │
     ▼
[2. Import Contacts] ──(Upload CSV -> Validate -> Review Grid -> Import)
     │
     ▼
[3. Select Template] ──(Select Template from drop-down list)
     │
     ▼
[4. Preview Messages] ──(Preview rendered dynamic placeholders list)
     │
     ▼
[5. Review Campaign] ──(Inspect details summary and sample text)
     │
     ▼
[Save Campaign] ──(Saved as DRAFT in Database)
```

---

## Step-by-Step Experience

### 1. Dashboard
* **Status**: Placeholder.
* **UX**: Displays info panel indicating readiness for future campaign statistics.

### 2. Campaigns Page
* **Status**: Active.
* **UX**: Displays a data table of current campaign names, categories, statuses, and contact counts, with options to open existing campaign wizards or launch a new campaign wizard.

### 3. Campaign Wizard Step 1: Details
* **Status**: Active.
* **UX**: User fills out Campaign Name, Category, and Description. Submitting creates a `DRAFT` campaign in the SQLite database and advances to the next step.

### 4. Campaign Wizard Step 2: Import Contacts
* **Status**: Active.
* **UX**: User uploads a CSV file. The UI immediately displays validation metrics (Total rows, Valid rows, Invalid rows, Duplicates) alongside a preview table of row details (Row number, Business Name, Phone, Status, Reason). Clicking **Import Contacts** saves the valid rows to the database.

### 5. Campaign Wizard Step 3: Select Template
* **Status**: Active.
* **UX**: User chooses from available templates in a dropdown. The UI displays the raw template body with its bracket placeholders.

### 6. Campaign Wizard Step 4: Preview Messages
* **Status**: Active.
* **UX**: The app automatically merges the selected template with the imported contacts and displays a preview grid (Business Name, Phone, Rendered text, Status) containing the personalized messages.

### 7. Campaign Wizard Step 5: Review
* **Status**: Active.
* **UX**: Displays a final summary of metadata alongside a preview block of the first contact's fully rendered text. Clicking **Save Campaign** saves changes to the database and returns the user to the Campaigns page.

---

## Unavailable Steps & Features
The following capabilities are currently **not available** in the UI:
* **WhatsApp Web Login**: There is no interface to view or authenticate a browser session.
* **Message Queue Management**: Users cannot inspect pending queue jobs, nor can they manually push campaigns into queue lists.
* **Campaign Sending Controls**: Pause, Resume, Stop, and Start campaign actions are missing.
* **Reply Handling**: There is no view or system logic to retrieve, display, or categorize received chat responses.
