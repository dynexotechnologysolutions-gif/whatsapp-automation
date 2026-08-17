# Phase 11 Implementation Plan — Production Hardening

## Guiding Principles

1. **Do not break Phase 10.** All 227 tests must remain green.
2. **Small, testable changes.** Each subphase is independently verifiable.
3. **No new dependencies.** Use existing libraries only.
4. **Preserve backward compatibility.** Existing APIs, config keys, and behaviors remain unchanged unless explicitly documented.
5. **Production safety first.** No change that could cause duplicate sends or data loss.

---

## Phase 11.1 — Debug Print Removal + Logging Foundation

**Goal:** Remove all `[DEBUG]` print statements from production code paths and replace them with proper logger calls.

**Files affected:**
- `app/messaging/transport.py`
- `app/messaging/browser_executor.py`
- `app/messaging/whatsapp_web_connector.py`
- `app/services/whatsapp_service.py`

**Implementation:**
1. Replace `print(f"\n[DEBUG] ...", flush=True)` with `logger.debug("...")`
2. Add module-level loggers to each affected file:
   ```python
   from app.utils.logger import get_logger
   logger = get_logger(__name__)
   ```
3. Ensure no `print()` calls remain in production code paths (tests may use `print` for diagnostics)

**Tests required:**
- Existing 227 tests must remain green
- No new tests required (behavior unchanged)

**Acceptance criteria:**
- `pytest tests -q` → 227 passed, 0 failed
- No `[DEBUG]` strings in production files
- No `print()` calls in production files (except `sys.stdout` redirection in `logger.py`)

**Rollback:**
- Revert individual file changes
- No database or config changes

---

## Phase 11.2 — Structured Logging Infrastructure

**Goal:** Add structured logging for connection, send, and campaign events with PII redaction.

**Files affected:**
- `app/utils/logger.py`
- `app/services/whatsapp_service.py`
- `app/messaging/whatsapp_web_connector.py`
- `app/worker/campaign_worker.py`

**Implementation:**
1. Add `log_event()` helper to `logger.py`:
   ```python
   def log_event(logger, event, **fields):
       logger.info("%s %s", event, " ".join(f"{k}={v}" for k, v in fields.items()))
   ```
2. Add PII redaction helper:
   ```python
   def redact_phone(phone: str) -> str:
       # Return only last 4 digits
       return f"***{phone[-4:]}" if len(phone) >= 4 else "***"
   ```
3. Add structured log events:
   - `connection.started` / `connection.success` / `connection.failed`
   - `send.started` / `send.success` / `send.failed` / `send.unknown`
   - `campaign.started` / `campaign.paused` / `campaign.resumed` / `campaign.stopped` / `campaign.completed`
   - `browser.session_lost` / `browser.reconnected`
4. Add `campaign_id`, `job_id`, `phone` (redacted), `state`, `error` fields where applicable

**Tests required:**
- Unit test for `redact_phone()`
- Unit test for `log_event()` format
- Integration test verifying log output contains expected fields

**Acceptance criteria:**
- Structured log events emitted for all major operations
- No raw phone numbers in logs
- No message contents in logs

**Rollback:**
- Revert `logger.py` changes
- No database or config changes

---

## Phase 11.3 — SendResult Delivery State Classification

**Goal:** Distinguish between confirmed failure and ambiguous send state.

**Files affected:**
- `app/messaging/base.py`
- `app/messaging/transport.py`
- `app/messaging/browser_executor.py`
- `app/messaging/whatsapp_web_connector.py`
- `app/worker/campaign_worker.py`
- `tests/test_whatsapp_connector.py`
- `tests/test_worker.py`
- `tests/test_phase9_connector_integration.py`
- `tests/test_phase9_campaign_integration.py`

**Implementation:**
1. Add `DeliveryState` enum to `app/messaging/base.py`:
   ```python
   class DeliveryState(str, Enum):
       SUCCESS = "SUCCESS"
       FAILED_BEFORE_SEND = "FAILED_BEFORE_SEND"
       UNKNOWN_AFTER_SEND = "UNKNOWN_AFTER_SEND"
   ```
2. Update `SendResult`:
   ```python
   @dataclass(slots=True)
   class SendResult:
       success: bool
       message_id: str | None = None
       error: str | None = None
       delivery_state: DeliveryState = DeliveryState.SUCCESS
   ```
3. Update `PlaywrightTransport.send_and_verify()`:
   - Return `DeliveryState.SUCCESS` on confirmation
   - Return `DeliveryState.FAILED_BEFORE_SEND` on chat-not-ready, open failure
   - Return `DeliveryState.UNKNOWN_AFTER_SEND` on timeout without confirmation
4. Update `CampaignWorker.process_pending_jobs()`:
   - SUCCESS → SENT
   - FAILED_BEFORE_SEND → FAILED
   - UNKNOWN_AFTER_SEND → FAILED (with distinct error: "Send status unknown; not retried to avoid duplicates")
5. Update all fakes and tests to use new `delivery_state` field

**Tests required:**
- Update existing send-result tests
- Add new test: UNKNOWN_AFTER_SEND is never retried
- Add new test: Worker distinguishes FAILED_BEFORE_SEND from UNKNOWN_AFTER_SEND

**Acceptance criteria:**
- All 227 existing tests updated and passing
- New tests for delivery state classification pass
- UNKNOWN_AFTER_SEND is never retried automatically

**Rollback:**
- Revert `SendResult` changes
- Revert worker changes

---

## Phase 11.4 — Campaign Recovery on Restart

**Goal:** Detect and recover stale RUNNING campaigns after application restart.

**Files affected:**
- `app/services/campaign_service.py`
- `app/worker/campaign_worker.py`
- `app/core/campaign_manager.py`
- `app/repositories/campaign_repository.py`
- `app/repositories/message_repository.py`

**Implementation:**
1. Add `recover_stale_campaigns()` method to `CampaignService`:
   - Find all campaigns with status RUNNING
   - For each, check if any jobs are in SENDING state
   - If SENDING jobs exist: reset them to PENDING (they were mid-flight at crash)
   - Transition campaign to PAUSED (not READY — user must explicitly resume)
   - Log recovery action
2. Call `recover_stale_campaigns()` during `CampaignService.__init__()` or on first access
3. Add `CampaignRepository.get_running_campaigns()` for efficient query
4. Add `MessageRepository.reset_sending_to_pending(campaign_id)` for atomic reset

**Tests required:**
- Test: Stale RUNNING campaign with SENDING jobs → PAUSED + jobs reset to PENDING
- Test: Stale RUNNING campaign with no SENDING jobs → PAUSED
- Test: Non-stale RUNNING campaign (all jobs SENT) → COMPLETED
- Test: Recovery does not affect already-completed campaigns

**Acceptance criteria:**
- After simulated crash + restart, stale campaigns are PAUSED
- No duplicate sends occur
- User can resume from PENDING jobs

**Rollback:**
- Remove `recover_stale_campaigns()` call
- No database schema changes

---

## Phase 11.5 — Graceful Shutdown + Resource Cleanup

**Goal:** Ensure browser and executor resources are cleaned up on application exit.

**Files affected:**
- `app/main.py`
- `app/services/whatsapp_service.py`
- `app/worker/campaign_worker.py`

**Implementation:**
1. Add `atexit` handler in `app/main.py`:
   ```python
   import atexit
   from app.services.whatsapp_service import get_whatsapp_service
   
   def _shutdown():
       try:
           get_whatsapp_service().shutdown()
       except Exception:
           pass
   
   atexit.register(_shutdown)
   ```
2. Add signal handlers for SIGINT/SIGTERM on non-Windows platforms
3. Document that daemon threads are still killed on hard kill (Ctrl+Break, task manager kill)
4. No changes to `BrowserExecutor` shutdown logic (already correct)

**Tests required:**
- Test: `atexit` handler calls service shutdown
- Test: Service shutdown is idempotent
- No new browser processes after shutdown

**Acceptance criteria:**
- Ctrl+C triggers graceful shutdown
- Browser closes within timeout
- Session lock released

**Rollback:**
- Remove `atexit` registration
- No database or config changes

---

## Phase 11.6 — SQLite WAL Mode + Concurrency

**Goal:** Improve SQLite concurrency and reliability.

**Files affected:**
- `app/database/connection.py`

**Implementation:**
1. Add WAL mode to `_configure_sqlite_engine()`:
   ```python
   cursor.execute("PRAGMA journal_mode=WAL")
   cursor.execute("PRAGMA synchronous=NORMAL")
   ```
2. Add `PRAGMA busy_timeout=5000` to handle lock contention
3. Document WAL mode implications:
   - Better concurrent read performance
   - Requires SQLite 3.7.0+ (universally available)
   - WAL files (`-wal`, `-shm`) are created alongside DB file

**Tests required:**
- Test: WAL mode is enabled on SQLite databases
- Test: Concurrent reads don't block writes
- Existing tests remain green

**Acceptance criteria:**
- WAL mode active on all SQLite connections
- No degradation in test performance
- No schema changes required

**Rollback:**
- Remove WAL pragma
- No data migration needed (WAL is auto-managed by SQLite)

---

## Phase 11.7 — UI Connector Injection Fixes

**Goal:** Fix dashboard and campaign_detail to use the same connector factory as campaigns page.

**Files affected:**
- `app/ui/dashboard.py`
- `app/ui/campaign_detail.py`

**Implementation:**
1. `dashboard.py`:
   - Change `_get_service()` to accept connector parameter or use `create_connector(load_settings())`
   - Currently: `CampaignService()` with default `MockConnector()`
   - Target: `CampaignService(connector=create_connector(load_settings()))`
2. `campaign_detail.py`:
   - Change `_sending_ready()` to accept service parameter instead of calling factory directly
   - Pass `service` from `render_campaign_detail()` to `_render_action_controls()`
   - Use `service._worker._connector.is_connected()` or expose connector via service

**Tests required:**
- Update `test_phase9_ui_integration.py` if needed
- Verify dashboard uses correct connector type

**Acceptance criteria:**
- Dashboard and campaigns page use same connector selection logic
- WhatsApp connection state visible consistently across all pages

**Rollback:**
- Revert individual file changes
- No database or config changes

---

## Phase 11.8 — Rate Limiting Configuration (Opt-In)

**Goal:** Add optional rate-limiting configuration without forcing it on users.

**Files affected:**
- `app/config.py`
- `app/worker/campaign_worker.py`
- `.env.example`

**Implementation:**
1. Add config fields to `AppSettings`:
   ```python
   whatsapp_rate_limit_per_hour: int | None = None
   whatsapp_rate_limit_per_day: int | None = None
   ```
2. Add rate-limit check in `CampaignWorker.process_pending_jobs()`:
   - Count jobs sent in current hour/day from database
   - If limit exceeded, return WorkerRun with skipped count
   - Log rate-limit event
3. Add environment variable support:
   - `WHATSAPP_RATE_LIMIT_PER_HOUR`
   - `WHATSAPP_RATE_LIMIT_PER_DAY`
4. Update `.env.example` with new fields
5. Default is `None` (unlimited) — no behavior change for existing users

**Tests required:**
- Test: Rate limit per hour enforced
- Test: Rate limit per day enforced
- Test: No rate limit when config is None
- Test: Rate limit does not affect already-sent jobs

**Acceptance criteria:**
- Rate limiting works when configured
- No behavior change when not configured
- Clear error message when rate limit hit

**Rollback:**
- Remove config fields
- Remove rate-limit check from worker

---

## Phase 11.9 — Full Verification + Regression

**Goal:** Ensure all Phase 11 changes are correct and no regressions exist.

**Implementation:**
1. Run full test suite: `pytest tests -q`
2. Run live test in mock mode: `pytest tests/test_phase10_live_smoke.py -q`
3. Run architecture tests: `pytest tests/test_architecture.py -q`
4. Run Phase 9 integration tests: `pytest tests/test_phase9_*.py -q`
5. Run Phase 10 resource leak tests: `pytest tests/test_phase10_resource_leak.py -q`
6. Verify no `print()` calls remain in production code
7. Verify no `[DEBUG]` strings remain
8. Verify all loggers use `get_logger(__name__)`

**Acceptance criteria:**
- 227+ tests passing, 0 failures
- No debug prints in production code
- No PII in logs
- All new features tested

---

## Implementation Order

| Order | Phase | Priority | Risk |
|---|---|---|---|
| 1 | 11.1 | P0 — Debug prints | Low |
| 2 | 11.3 | P0 — SendResult classification | Medium |
| 3 | 11.4 | P1 — Campaign recovery | Medium |
| 4 | 11.2 | P1 — Structured logging | Low |
| 5 | 11.5 | P1 — Graceful shutdown | Low |
| 6 | 11.6 | P2 — WAL mode | Low |
| 7 | 11.7 | P2 — UI connector fixes | Low |
| 8 | 11.8 | P3 — Rate limiting | Low |
| 9 | 11.9 | P0 — Full verification | Low |

---

## Test Strategy

### Unit Tests
- Delivery state classification
- Campaign recovery logic
- Rate-limit enforcement
- Phone redaction
- Log event formatting

### Integration Tests
- Stale campaign recovery end-to-end
- Send result propagation through worker
- Graceful shutdown with active campaign
- WAL mode concurrent access

### Regression Tests
- All 227 existing tests must pass
- No modification to test expectations unless production contract changes
- No weakening of assertions

### Live Tests
- Keep `RUN_LIVE_WHATSAPP=1` gating
- No automatic WhatsApp sends during normal test runs

---

## Rollback Strategy

Each phase is independently rollbackable:
1. Code changes are isolated to specific files
2. No database schema changes in Phase 11
3. No config key removals (only additions)
4. Feature flags for optional features (rate limiting)

If a phase introduces a regression:
1. Revert the specific phase changes
2. Run full test suite to confirm green
3. Re-plan the specific feature with more conservative approach
