# whatsapp-automation

Streamlit-based WhatsApp campaign automation: upload contacts, pick a template, and send messages through WhatsApp Web with a single persistent browser session.

## Features
- CSV contact upload with phone validation (phonenumbers)
- Message template management
- Campaign lifecycle: READY → RUNNING → PAUSED/COMPLETED, with pause/resume
- Continuous pass: all PENDING jobs processed in one run (no per-message resume)
- One persistent WhatsApp Web browser — in-app chat switching instead of per-message reloads
- Safe connection-loss handling (in-flight job failed, remaining stay PENDING, campaign paused)
- Rate limiting between sends, stop support, structured log events

## Requirements
- Python 3.11+
- Streamlit, Pandas, SQLAlchemy, Pydantic, python-dotenv, phonenumbers, Playwright

## Setup

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python -m playwright install chromium
```

## Configuration

Copy `.env.example` to `.env` and set:
- `DATABASE_URL` — SQLite (default) or Postgres
- `MESSAGING_PROVIDER` — `mock` (default) or `whatsapp_web`
- `WHATSAPP_ENABLED` — `false` (default) or `true`
- `WHATSAPP_BROWSER_HEADLESS` — `false` (default) or `true`

## Run

```bash
streamlit run app/main.py
```

Open http://localhost:8501, connect WhatsApp Web (QR scan once, session persists), create a campaign, upload contacts, and start it.

## Tests

```bash
python -m pytest tests -q
```

Live WhatsApp tests are opt-in via `RUN_LIVE_WHATSAPP=1` + `TEST_WHATSAPP_NUMBER`.

## Project docs
`ARCHITECTURE.md`, `IMPLEMENTATION_PLAN.md`, `IMPLEMENTATION_STATUS.md`, `PHASE_*_IMPLEMENTATION_PLAN.md`