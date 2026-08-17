# Phase 11 PRD — Production Hardening

## Objective

Transform the currently working Phase 10 WhatsApp automation system into a more reliable production-grade system without breaking existing functionality.

## Scope

### In Scope
1. Remove debug prints from production code paths
2. Fix UI connector injection inconsistencies
3. Add structured logging for connection, send, and campaign events
4. Add campaign recovery for stale RUNNING campaigns after restart
5. Add message delivery state classification (SUCCESS / FAILED_BEFORE_SEND / UNKNOWN_AFTER_SEND)
6. Add bounded retry policy with explicit safety rules
7. Add graceful shutdown hooks
8. Add SQLite WAL mode for better concurrency
9. Add stale RUNNING campaign detection on app startup
10. Add regression tests for all new behavior

### Out of Scope
- New UI features
- New messaging providers
- Cloud deployment
- Multi-user support
- AI reply analysis
- Schema changes (MessageJob table structure stays the same)
- Changing MessagingConnector interface
- Changing BrowserExecutor single-owner model

## Requirements

### A. Connection Management

**Current behavior:**
- `WhatsAppService.connect()` acquires session lock, starts executor, returns CONNECTED/QR_REQUIRED/ERROR
- Monitor thread polls QR during login
- Disconnect closes browser and shuts down executor
- If shutdown times out, service enters RECOVERY_BLOCKED

**Gaps:**
- Debug prints (`[DEBUG]`) in production code paths
- No connection health check on startup
- No automatic detection of stale session directory locks from crashed processes
- No exponential backoff for reconnect attempts

**Requirements:**
1. Replace all `[DEBUG]` print statements with structured logger calls
2. Add `WhatsAppService.ping()` that returns connection health without side effects
3. Add startup check: if previous session was RECOVERY_BLOCKED, show clear UI message
4. Document that reconnect must be manual (no automatic reconnect loops)

### B. Message Delivery Reliability

**Current behavior:**
- `send_message()` returns `SendResult(success=True/False, error=...)`
- Worker marks job SENT on success, FAILED on any failure
- No differentiation between failure types

**Gaps:**
- UNKNOWN send result (timeout) is treated same as confirmed failure
- No way to distinguish "failed before send" from "sent but delivery unknown"
- No retry policy

**Requirements:**
1. Extend `SendResult` with `delivery_state` field:
   - `SUCCESS` — confirmed sent
   - `FAILED_BEFORE_SEND` — chat did not open, type failed, etc.
   - `UNKNOWN_AFTER_SEND` — send action completed but confirmation timed out
2. Worker must handle all three states:
   - SUCCESS → SENT
   - FAILED_BEFORE_SEND → FAILED
   - UNKNOWN_AFTER_SEND → FAILED (with distinct error message)
3. **NEVER automatically retry UNKNOWN_AFTER_SEND** — duplicate-send safety
4. Add UI note in campaign detail: "FAILED may mean message was not sent OR delivery status is unknown"

### C. Campaign Recovery

**Current behavior:**
- If app crashes during RUNNING, campaign stays RUNNING
- No mechanism to detect or recover stale campaigns
- Worker re-reads campaign status between jobs, but only during active pass

**Gaps:**
- Stale RUNNING campaigns after app restart
- No way to resume partially completed campaigns automatically
- No visibility into how many jobs were in-flight at crash time

**Requirements:**
1. On app startup / campaign list render, detect campaigns with status RUNNING that have SENDING jobs
2. Transition stale RUNNING campaigns to PAUSED (not back to READY)
3. Show user: "Campaign was interrupted. Resume to continue from pending jobs."
4. Already-SENT jobs must never be re-sent
5. Jobs in SENDING state (mid-crash) must be reset to PENDING for retry

### D. Pause/Resume/Stop Reliability

**Current behavior:**
- Pause: sets campaign to PAUSED, worker honors at next job boundary
- Resume: sets campaign to RUNNING, worker continues
- Stop: sets campaign to STOPPED, worker honors at next job boundary
- All state changes are persisted immediately

**Gaps:**
- No verification that pause/stop actually took effect before next job
- Worker re-reads status between jobs, but there's a race window

**Requirements:**
1. Verify current behavior is correct (audit shows it is)
2. Add test for rapid pause/resume/stop sequences
3. No code changes required unless test reveals defect

### E. Browser Failure Recovery

**Current behavior:**
- BrowserExecutor marks itself dead on TransportSessionLost
- WhatsAppService reflects ERROR state
- User must manually reconnect
- If shutdown times out, RECOVERY_BLOCKED prevents new browser

**Gaps:**
- No stale browser process detection on startup
- No cleanup of abandoned Chromium processes
- Debug prints clutter error paths

**Requirements:**
1. Add `BrowserExecutor._cleanup_stale_processes()` that runs on transport creation
2. Document RECOVERY_BLOCKED behavior in UI
3. Remove debug prints

### F. Logging / Observability

**Current behavior:**
- Basic StreamHandler to stdout
- Format: `%(asctime)s | %(levelname)s | %(name)s | %(message)s`
- No structured data

**Gaps:**
- No structured logging
- No correlation IDs
- No PII redaction
- Debug prints in production code

**Requirements:**
1. Replace all `print()` debug statements with `logger.debug()`
2. Add structured log fields for:
   - `campaign_id` — on campaign events
   - `job_id` — on job events
   - `phone` — on send events (last 4 digits only for privacy)
   - `operation` — connect, send, disconnect, etc.
   - `state` — connection/campaign state
   - `error` — error messages
3. Add PII redaction for phone numbers in logs
4. Do NOT log full message contents

### G. Retry Policy

**Current behavior:**
- No retries
- One send attempt per job
- FAILED jobs stay FAILED

**Gaps:**
- No differentiation between retryable and non-retryable failures
- No backoff strategy
- No max retry count

**Requirements:**
1. **NEVER retry UNKNOWN_AFTER_SEND** — duplicate-send safety
2. Retry only `FAILED_BEFORE_SEND` with:
   - Max 3 attempts per job
   - Exponential backoff: 5s, 15s, 45s
   - Only retry if campaign is still RUNNING
3. Add `attempt_count` tracking (already exists in MessageJob)
4. After max retries, mark PERMANENTLY_FAILED
5. **No automatic retry in Phase 11** — implement retry infrastructure but keep default behavior as "no retry" until Phase 12

### H. Production Safety

**Current behavior:**
- Live tests gated behind `RUN_LIVE_WHATSAPP=1` env var
- TEST_WHATSAPP_NUMBER required for live tests
- Mock connector default
- whatsapp_enabled flag required

**Gaps:**
- No rate limiting beyond `delay_between_sends`
- No daily/hourly send limits
- No confirmation for bulk operations

**Requirements:**
1. Preserve all existing safety gates
2. Add rate-limit configuration (optional, default unlimited):
   - `max_messages_per_hour`
   - `max_messages_per_day`
3. Document that rate limiting is opt-in, not forced
4. Add warning if sending >100 messages without rate limits configured

### I. Database Consistency

**Current behavior:**
- SQLite with `check_same_thread=False`
- Foreign keys enabled via PRAGMA
- Engine/session factory cached via LRU (maxsize=8)
- No WAL mode

**Gaps:**
- No WAL mode (writer blocks readers)
- Engine cache never cleared in production (only in tests)
- No explicit transaction boundaries beyond optional `session` parameter

**Requirements:**
1. Enable WAL mode for SQLite databases
2. Add `PRAGMA journal_mode=WAL` to `_configure_sqlite_engine()`
3. Document that WAL mode requires SQLite 3.7.0+ (universally available)
4. Add bounded engine cache eviction on database URL change
5. No schema changes

## Non-Goals

- Changing the MessagingConnector interface
- Adding new MessageJob states (table structure unchanged)
- Adding new CampaignStatus values
- Changing the BrowserExecutor single-owner model
- Adding WhatsApp API connector
- Multi-user support
- Cloud sync
