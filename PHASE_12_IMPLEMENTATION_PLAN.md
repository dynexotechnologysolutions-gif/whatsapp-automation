# Phase 12 Implementation Plan — Continuous Campaign Execution + Persistent WhatsApp Web Session

## Guiding Principles

1. **Do not break Phase 11.** All Phase 11 tests remain green (baseline 305 passed / 2 skipped; now 318 passed / 2 skipped).
2. **Continuous by default.** A started campaign processes ALL PENDING jobs until one of: no pending work (→ COMPLETE), user Pause/Stop, graceful shutdown, WhatsApp session/connection lost, or an unrecoverable error.
3. **No reload per message.** One WhatsApp Web page is loaded once and reused for the whole campaign; chats are switched in-app.
4. **Safety preserved.** No auto-retries, no duplicate sends, no schema/DeliveryState changes, single browser owner, sequential sends only, no PII in logs.

---

## Root Cause (STEP 1 audit)

- `CampaignWorker.process_pending_jobs` already iterated all PENDING jobs (unit tests proved multi-job passes); the "one message per run" symptom was **not** a loop bug.
- Every real send did a full `page.goto("https://web.whatsapp.com/send?phone=...", networkidle)` in `transport.open_chat` — a full WhatsApp Web reload per message. After the first message this is slow/unreliable: `is_chat_ready` (30s) or `networkidle` can time out, and a mid-send `TransportSessionLost` permanently killed the executor, failing every remaining job.
- A silent worker-thread death (unhandled repository exception outside the per-job `try`) left the campaign RUNNING with PENDING jobs; the next app start recovered it to PAUSED — the observed "click Resume, one more send, stops again" pattern.

## Files Changed

- `app/worker/campaign_worker.py` — connection-lost handling, no-silent-death, lifecycle log events.
- `app/messaging/transport.py` — in-app chat switching with `/send` deep-link fallback.
- `tests/fakes.py` — `FakeBrowserTransport` mirrors the search-first/fallback decision (`search_fails_for`, `deep_link_reloads`).
- `tests/test_phase12_continuous_worker.py` — new (13 tests, STEP 15 A–L + fallback).
- `tests/test_phase9_campaign_integration.py`, `tests/test_worker_session_loss.py`, `tests/test_phase11_9_connector_safety.py` — updated to the Phase 12 connection-loss contract (in-flight job FAILED/ambiguous; remaining jobs PENDING; campaign PAUSED).
- `tests/test_phase9_ui_integration.py` — QR smoke test adapted to Streamlit 1.50 AppTest API (`from_function` + `imgs`).

## STEP 2 — Continuous worker lifecycle

- Keep iterating all PENDING jobs in one pass (existing behavior, now hardened).
- **Connection lost** (`_is_connection_lost` markers: "WhatsApp session lost", "WhatsApp session not connected", "Browser session lost", "shutting down", "Connection attempt timed out"): the in-flight job is marked FAILED with an `AMBIGUOUS:` prefix (never auto-retried), remaining jobs stay PENDING, and the campaign transitions RUNNING → PAUSED so Resume re-kicks the worker after the user reconnects.
- **No silent thread death:** repository writes are guarded; a failing write aborts the pass with a logged summary instead of crashing the daemon thread.
- **Lifecycle events:** `campaign.worker.pass_started`, `campaign.worker.connection_lost`, `campaign.worker.pass_completed` (structured, no PII).

## STEP 5 — Persistent page + in-app chat switching

- `PlaywrightTransport.open_chat` first switches to the target chat through WhatsApp Web's in-app search box (semantic selector `div[data-testid="cell-frame-container"]`), matching the existing `chat_search` selector family — no reload.
- If no in-app match exists (new number without a prior chat), it falls back to the `/send` deep link (one full reload) and logs `whatsapp.chat.deep_link_fallback`.
- The persistent context (`launch_persistent_context`) and single-owner `BrowserExecutor` are unchanged; exactly one browser/context/page serves the whole campaign.

## STEP 6 — Delivery, rate limit, connection

- `DeliveryState` semantics and the "UNKNOWN → never auto-retried" rule are unchanged.
- Pacing (rate limiter, monotonic min-send interval, cooperative stop-event polling) is unchanged.
- Session persistence (WAL, `session_lock`, per-op sessions) is unchanged.

## STEP 15 — Tests A–L (`tests/test_phase12_continuous_worker.py`)

A 5 jobs in one pass → COMPLETED · B campaign stays RUNNING between jobs (never PAUSED) · C pause after 2 → 3 PENDING; resume continues with no re-send · D browser launched once · E page reused, `deep_link_reloads == 0` · F one launch across pause+resume · G no disconnect during campaign · H UNKNOWN not auto-retried · I connection loss → remaining PENDING + PAUSED · J rate limit enforced · K stop interrupts · L one open + one `load_wa` for the whole campaign. Plus: new-number fallback reloads exactly once.

## STEP 16 — Live-safe verification

- After fake/integration passes (done), run the single-message live smoke, then a controlled real campaign of **max 3 numbers** and verify: browser launched once, no reload between messages, no Resume clicks, no duplicate sends.

## STEP 19/20 — Verification + safety

- `pytest tests -q` → 318 passed, 2 skipped.
- No schema/MessageStatus/DeliveryState changes; no auto-retry; no duplicate send; no second browser owner; sequential sends; redacted logs (never phone numbers or message bodies).