# PHASE 8 IMPLEMENTATION PLAN — WhatsApp Web Connector

Status: PLANNING ONLY — approval required before any implementation.
Baseline: 87 tests passing (`pytest`, verified). No production/test/dependency/config/documentation file is modified by this plan; this document is the deliverable.
Revision: v5 — v4 (short `check_login` polling, `connect()` human-login-non-blocking semantics, headless qualification, profile-lock/security, lock discipline) plus review #3: shutdown-timeout **never** permits a replacement browser session (RECOVERY_BLOCKED); process-level `SessionLock`; WhatsAppService as sole state authority; QR generation guard; Streamlit rerun-identity acceptance test; dependency-enforcement architecture tests; headless deferred as experimental; live tests isolated session dir; no sensitive logging; test-count replaced by required test categories.

---

## 1. Executive Verdict

Phase 8 — WhatsApp Web Connector is the confirmed next phase. The existing architecture supports the required shape: `MessagingConnector` is a stable 4-method boundary (`app/messaging/base.py`), the worker depends only on it (`app/worker/campaign_worker.py`), and `MockConnector` is the only implementation. The two designated files are 0-byte stubs and disconnected in the graph.

**Blocking issue resolved in this revision:** synchronous Playwright objects must never be shared across threads. Phase 8 therefore introduces a **single-owner browser thread** (`BrowserExecutor`) with a FIFO command queue. All browser/Playwright operations execute on that one thread; worker, Settings, and service threads only submit commands and wait for results. **No code path ever shares a Playwright object between threads.**

Verified facts from the current checkout (not historical docs):

- `app/messaging/whatsapp_web_connector.py` — 0 bytes, untracked, zero graph edges.
- `app/services/whatsapp_service.py` — 0 bytes, untracked, zero graph edges.
- `app/services/campaign_service.py:114-118` — the only production hard-code of connector selection (`CampaignWorker(connector=MockConnector(), ...)`).
- `CampaignService()` construction sites (exhaustive): production = `app/ui/campaigns.py:13-14` (`_get_campaign_service()`) and `app/ui/dashboard.py:11` (`_get_service()`); tests = 6 `CampaignService(` fixtures + 2 `CampaignWorker(` constructors — none pass a connector.
- `app/ui/settings.py:35-37` — renders `MockConnector()` status; states WhatsApp connector "ships in a later phase".
- `app/worker/campaign_worker.py:46,51,143-144` — `delay_between_sends` already exists; throttling needs zero worker changes.
- No browser-automation dependency in `requirements.txt`; no `.env` (only `.env.example`).
- No `conftest.py` and no existing Fake/mock infrastructure in `tests/`.
- `message_jobs` already has `status` / `attempt_count` / `error_message` / `sent_at` — sufficient. **No schema change.**

---

## 2. Architecture

### 2.1 Component structure (required)

```
                         ┌──────────────────┐
                         │   Streamlit UI   │   (never owns browser objects)
                         └────────┬─────────┘
                                  │ Settings commands (via service)
                         ┌────────▼─────────┐
                         │  WhatsAppService │   lifecycle owner; module singleton
                         └────────┬─────────┘
                         ┌────────▼─────────┐
                         │ WhatsAppWeb      │   implements MessagingConnector semantics
                         │ Connector        │
                         └────────┬─────────┘
                         ┌────────▼─────────┐
                         │  BrowserExecutor │   SINGLE OWNER thread + FIFO command queue
                         └────────┬─────────┘
                         ┌────────▼─────────┐
                         │ Playwright       │   created lazily ON the owner thread
                         │ Transport        │
                         └────────┬─────────┘
                              Chromium

CampaignWorker → MessagingConnector ──► same shared WhatsAppWebConnector
```

### 2.2 One-way dependency graph (no cycles)

```
Streamlit UI (settings.py, campaigns.py, campaign_detail.py)
  → app/messaging/factory.py            (create_connector — selects Mock vs WhatsApp only)
      → app/services/whatsapp_service.py (owns lifecycle + the shared WhatsAppWebConnector)
          → app/messaging/whatsapp_web_connector.py
              → app/messaging/browser_executor.py (single owner thread + command queue)
                  → app/messaging/transport.py (BrowserTransport | PlaywrightTransport)
                      → app/messaging/base.py (MessagingConnector contract)

Campaigns UI → CampaignService → CampaignWorker → MessagingConnector
```

- `factory` imports `whatsapp_service` **lazily (only when WhatsApp is enabled)**. `whatsapp_service` never imports `factory`; `whatsapp_web_connector` never imports `factory` or `whatsapp_service`. One-way.
- **No top-level `import playwright` anywhere in `app/`** — `transport.py` imports Playwright lazily inside the owner-thread factory. This keeps Streamlit AppTest and the existing suite importable without Playwright installed.
- `CampaignService` never imports Playwright, never selects a connector, never touches browser/QR logic.
- `CampaignWorker` remains completely unaware of Playwright, QR codes, browser selectors, WhatsApp Web, and browser sessions.

### 2.3 Responsibility contract (explicit, no overlap)

| Component | Owns | Must NOT own |
|---|---|---|
| `factory.create_connector` | Choosing `MockConnector` vs the shared WhatsApp connector | Lifecycle, browser objects |
| `WhatsAppService` | **Sole state authority**, lifecycle, module singleton, connection-op token, QR/error state, `_qr_generation`, connector creation, login-polling loop, session lock | Connector-selection logic, Playwright execution |
| `WhatsAppWebConnector` | `MessagingConnector` ↔ executor translation, SendResult mapping | Application connection state, Streamlit state, transport implementation |
| `BrowserExecutor` | The single owner thread, command queue, result/error propagation, browser shutdown | Streamlit state, service state |
| `PlaywrightTransport` | Playwright objects, selectors, DOM interaction | Anything Streamlit-related |
| `SessionLock` | Process-level exclusive ownership of `whatsapp_session_dir`; controlled acquire/release | Connection state, browser objects |
| Streamlit UI | Rendering state from the service | Browser objects, lifecycle decisions |

### 2.4 MessagingConnector contract invariant

`connect()`, `is_connected()`, `send_message()`, `disconnect()` are frozen. `app/messaging/base.py` and `app/worker/campaign_worker.py` receive **NO** changes (hard rule, §15).

### 2.5 Single source of truth — who owns connection state (review #3)

**Only `WhatsAppService` may mutate application-level connection state** (`ConnectionState`, `_qr_image`, `_error`, `_op_token`, `_qr_generation`). The connector, executor, and transport never mutate service state — they only return results/events (`ConnectResult`, `SendResult`, `(logged_in, qr_bytes)`, typed executor errors). When a connector/executor report conflicts with service state, the **service is authoritative**. The connector exposes the raw executor result and a cached `is_connected()` for worker gating only; it is a translator (`MessagingConnector ↔ BrowserExecutor`), not a state owner. This eliminates the `Service says CONNECTED / Connector says ERROR / Executor says dead / Transport says closed` divergence class.

### 2.6 Dependency enforcement (architecture tests, review #3)

A static import-scope test (`tests/test_architecture.py`, AST-based) forbids these edges and fails the build if any appears:

- `app/worker/campaign_worker.py` → `playwright` or `whatsapp_service` (worker stays connector-only)
- `app/messaging/transport.py` → `whatsapp_service`, → any UI module
- `app/messaging/browser_executor.py` → `whatsapp_service`, → any UI module
- `app/messaging/whatsapp_web_connector.py` → `streamlit`, → `factory`
- `app/services/campaign_service.py` → `playwright`, → `whatsapp_service` (connector injected, never imported)
- `app/messaging/factory.py` → any UI module
- any module → `st.session_state` outside `app/ui/`

Plus: **no module-scope `import playwright` anywhere in `app/`** (AST scan), and `import app.main` must succeed when Playwright is unavailable (mock mode usable).

---

## 3. Playwright thread-safety model (CRITICAL — resolves the blocking issue)

**A Python `Lock` around synchronous Playwright objects is not thread-safe. Browser/context/page objects have single-thread ownership.** All Playwright operations execute on exactly one dedicated **browser-owner thread**.

### 3.1 `app/messaging/browser_executor.py` (CREATE)

- Constructor: `BrowserExecutor(transport_factory: Callable[[], BrowserTransport], command_timeout_s: float = 60.0)`.
- `start()` spawns the browser-owner thread (`whatsapp-browser`, daemon). The owner thread runs `_run_loop()`: it calls `transport_factory()` **once, on itself**, to instantiate `PlaywrightTransport`, then drains a FIFO `queue.Queue` of commands.
- `submit(op, *args, timeout_s=None) -> Any` — enqueues a `_Command(op, args, result_event, result_holder)` and blocks on its result event. Called from **any** thread (worker daemon, Settings/main thread, service monitor). Ops: `"connect"`, `"check_login"`, `"capture_qr"`, `"ping"`, `"send"`, `"close"` — each maps to one transport operation or composite. **Every command is short and bounded (≤ 1–3 s for `check_login`); no long-running command ever occupies the owner thread**, so the queue stays responsive (review #2, §3.9).
- **Result/exception propagation:** the owner thread catches transport exceptions and converts them to a typed `ExecutorError` delivered to the waiting caller. Playwright exceptions **never** escape the owner thread. If the owner thread dies, all pending callers are released with `BrowserSessionLost`.

### 3.2 Command ops

| Op | Owner-thread execution | Caller gets |
|---|---|---|
| `"connect"` | factory→launch persistent context→load wa→detect logged-in/QR→capture QR if needed | `ConnectResult(state=CONNECTED\|QR_REQUIRED\|ERROR, qr_bytes\|None, error\|None)` |
| `"check_login"` | single short poll of `is_logged_in()` (+ QR refresh), bounded 1–3 s | `(logged_in: bool, qr_bytes\|None)` |
| `"capture_qr"` | `transport.capture_qr()` | `bytes \| None` |
| `"ping"` | `transport.is_alive()` (+ pane check, short timeout) | `bool` |
| `"send"` | **one composite unit**: open_chat→wait_chat_ready→type→send→verify | `SendResult` |
| `"close"` | `transport.close()`; mark executor finished | `None` |

### 3.3 Timeout behavior

- Caller-side timeout on `submit`: the caller receives a `TimeoutError` **but the command is never cancelled mid-flight** — synchronous Playwright ops cannot be safely interrupted. The owner thread finishes the command; queued commands wait their turn. A subsequent `send` therefore always runs strictly after the previous one completes (single-thread ownership preserved; no interleaving possible).

### 3.4 Cancellation behavior

- Commands still in the queue (not yet started) may be dropped (used by shutdown). **In-flight commands are never cancelled.**

### 3.5 Shutdown behavior

- `shutdown(timeout_s)`: posts a stop sentinel; the owner thread finishes the in-flight command, runs `transport.close()`, then exits. `shutdown` joins with a bounded wait and returns `terminated: bool`. `shutdown` is **idempotent**.
- **If the owner thread cannot stop in time (review #3 — P0):** the executor records `terminated=False` and the service enters **RECOVERY_BLOCKED** (state `ERROR` + `executor_not_terminated=True`). **A new executor is NEVER created and a new browser NEVER launched while any previous owner thread may still be alive** — the shutdown timeout must never permit a replacement browser session. Recovery = application restart (UI message: "Previous browser session could not be stopped safely. Restart the application before reconnecting."). Chromium subprocess cleanup on hard kill is handled by Playwright at process exit; an abandoned thread is logged, not silently replaced.

### 3.6 `disconnect()` vs in-flight send

- `disconnect()` submits op `"close"` on the FIFO queue, so it executes **after** any in-flight send completes. If a send is wedged past the caller timeout, the escalation path is `shutdown()` (bounded), never a mid-send teardown.

### 3.7 Browser-thread death / crash recovery

- If the owner thread dies (unhandled exception) or the browser/context/page is lost, the executor marks itself `dead`, stores the fatal error, releases all pending waiters with `BrowserSessionLost`, and every later `submit` raises `BrowserSessionLost`.
- The connector maps this to `ConnectionState.ERROR`. **Reconnect (review #3 — P0 hard rule):** `WhatsAppService` calls `executor.shutdown()` (no-op when dead) and joins the old thread. A **brand-new executor** is built **only after the old owner thread is definitively terminated** (`terminated=True`, or the thread object `is_alive()` is `False`). If termination cannot be confirmed, reconnect is refused and the service stays **RECOVERY_BLOCKED** (`ERROR` + `executor_not_terminated=True`) until restart. ⇒ **At most one live browser session per process, always** — a shutdown timeout never permits `BrowserExecutor A → Chromium A` and `BrowserExecutor B → Chromium B` to coexist. This invariant is asserted by a dedicated test (§14.2, §15.7).

### 3.8 Serialization of concurrent sends

- Sends are a **single composite op** (`"send"`) executed as one unit on the owner thread: `open_chat(A)→type(A)→send(A)` completes fully before `send(B)` starts. The FIFO queue makes interleaving structurally impossible (point 12 of the review). A test asserts the recorded command sequence shows no interleaving.

### 3.9 Queue responsiveness (review #2 — why no long-running command exists)

The owner thread never executes a long-running command. `check_login` is a single short poll (1–3 s); the **service monitor** owns the login-wait loop (§6) and paces `check_login`/`capture_qr` submissions with its own sleep. Consequences:

- The Settings **Refresh** button (`"capture_qr"`) is serviced promptly — it never sits behind a 120 s waiter.
- **Disconnect during QR wait** is responsive: `"close"` is enqueued and executes after the current short command, never after a multi-minute poll.
- The single-owner-thread invariant is fully preserved; responsiveness comes from short commands + service-side pacing, never from splitting browser work across threads.

---

## 4. Transport creation path (single path, exactly one live session)

```
WhatsAppService (singleton)
  → get_connector() creates the ONE WhatsAppWebConnector
      → connector creates the ONE BrowserExecutor(transport_factory=PlaywrightTransportFactory)
          → owner thread instantiates PlaywrightTransport lazily, on itself
```

- **At most one WhatsApp browser session per application process and configured session directory** (review #2): the service singleton ensures one connector → one executor within a process. A second `connect()` while `CONNECTING`/`CONNECTED` is refused by the service (asserted by a profile-lock test). Two separately launched processes must not share the same `whatsapp_session_dir` — the second process must fail with a controlled, user-facing error (§12).
- `connect()` after a crash/ERROR creates a new executor **only after the old owner thread is definitively terminated** (§3.7). A shutdown timeout → **RECOVERY_BLOCKED**; reconnect is refused until restart.
- **Tests never instantiate real `PlaywrightTransport`.** Every test injects `FakeBrowserTransport` (via `transport_factory`), or drives the connector/executor directly with fakes. Real Playwright is exercised only in the 8C browser smoke and manual/live verification.

---

## 5. Connection state machine (explicit)

`app/messaging/connection_state.py` defines `ConnectionState` + `validate_transition(current, new)` mirroring the existing `app/core/campaign_manager.py` pattern.

| From | To (valid) |
|---|---|
| `DISCONNECTED` | `CONNECTING` |
| `CONNECTING` | `CONNECTED` \| `QR_REQUIRED` \| `ERROR` \| `DISCONNECTED` |
| `QR_REQUIRED` | `CONNECTED` \| `ERROR` \| `DISCONNECTED` |
| `CONNECTED` | `DISCONNECTED` \| `ERROR` |
| `ERROR` | `CONNECTING` \| `DISCONNECTED` |

**Prohibited (asserted by tests):**
- `DISCONNECTED → CONNECTED`
- `QR_REQUIRED → CONNECTED` without successful login detection (only after a `check_login()` confirms the pane)
- `ERROR → CONNECTED` without a new connection attempt (must pass through `CONNECTING`)
- `CONNECTED → CONNECTING` (must pass through `DISCONNECTED`)

Additionally (asserted by tests):
- `CONNECTING → CONNECTING` must be **rejected** — no duplicate connection operation while `CONNECTING` (invariant: no duplicate profile launch).
- `QR_REQUIRED → QR_REQUIRED` is **allowed only as a no-op** (the state setter treats same-state writes as no-ops, not transitions). A QR refresh while `QR_REQUIRED` updates `_qr_image` without a state transition.
- `ERROR → ERROR` with `executor_not_terminated=True` (**RECOVERY_BLOCKED**) — no transition out of it except restart.

**State authority (§2.5):** only `WhatsAppService` mutates `ConnectionState`. The executor/transport report events; the service applies them under token + generation checks. `BrowserSessionLost` from the executor is mapped by the service to `ConnectionState.ERROR`.

State transitions are applied only by `WhatsAppService` (service-initiated) and the executor results; both re-check the connection-op token before writing.

---

## 6. connect() / check_login() polling contract (precise)

- **`connect()` (contract — review #3, item 4):** **synchronous browser startup + non-blocking human QR authentication.** `connect()` starts/restores the browser session and blocks until the launch resolves, returning at exactly one of `CONNECTED` (session restored), `QR_REQUIRED` (session missing), or `ERROR`. It **never** waits for a human QR scan and never waits out the full `connect_timeout_s`. It is **refused** if already `CONNECTING`/`CONNECTED`, or if the previous executor is not terminated (**RECOVERY_BLOCKED**, §3.7).
- **`check_login()` (short, bounded command):** a single poll of `is_logged_in()` (+ QR refresh) executed on the owner thread, bounded to 1–3 s. It is **not** a long-running command.
- **The service monitor is the login-wait loop (review #2).** While state is `QR_REQUIRED` and within `whatsapp_connect_timeout_s`, the monitor thread repeatedly: submits `check_login`, sleeps a poll interval, submits `capture_qr` periodically — and applies results with a token check so a stale monitor cannot clobber a newer disconnect/connect. On `logged_in=True` it transitions `QR_REQUIRED → CONNECTED`; on timeout it transitions `→ ERROR("QR scan timed out.")`.
- **Neither may independently launch or replace the browser session.** `connect()` owns launch; `check_login` only polls. Both go through the single executor, which is the sole owner of the browser lifecycle.

---

## 7. QR image lifecycle (complete)

1. Owner thread detects no session during `"connect"` → sets `QR_REQUIRED`, calls `transport.capture_qr()` → returns `qr_bytes` in the `ConnectResult` → service stores `_qr_image` and sets state.
2. **Refresh:** the Settings "Refresh" button submits `"capture_qr"`; the monitor thread also refreshes QR at each `check_login` poll tick. Both are short commands (§3.9) — the Refresh button is serviced promptly, never blocked behind a long login waiter. New bytes are stored only when they differ from the current bytes (hash comparison) to avoid image flicker.
3. **Cleared immediately after successful login detection**, before state is set to `CONNECTED`.
4. **Cleared on disconnect and on `ERROR`.**
5. **A stale QR can never remain visible after `CONNECTED`:** the QR bytes are cleared first, then state→`CONNECTED`; the Settings page renders `st.image(qr_image())` only while state is `QR_REQUIRED`.
6. **`capture_qr()` temporarily returning `None`:** keep the last known bytes and render a "Waiting for QR…" caption; if `None` persists for N consecutive refresh ticks, transition to `ERROR("QR capture failed")`.
7. **Generation guard (review #3 — P1):** the service maintains `_qr_generation` (incremented on every connect/disconnect and QR refresh). Each `capture_qr` submission carries the generation at submission time; a result is applied **only if its generation still matches the current one**. A stale refresh result can never overwrite newer QR state, even though FIFO already orders the browser-side captures. Connector/executor may return `qr_bytes` with a generation tag; the service is the only writer of `_qr_image`.

---

## 8. Send semantics (strict terminology) and verification

**`SendResult.success=True` means "submission confirmed in WhatsApp Web UI" — i.e., the outgoing message was accepted/rendered by WhatsApp Web. It is NOT "delivered", NOT "received", NOT "read".**

This terminology is applied consistently in:
- `WhatsAppWebConnector` docstrings and `SendResult` mapping (the connector never claims delivery).
- Worker behavior documentation (`AI_HANDOFF.md`): `SENT` = "submitted to WhatsApp Web".
- UI: the campaign-detail metric label reads **"Sent — Submitted to WhatsApp Web"** (with the invariant **SENT ≠ DELIVERED ≠ READ** documented in the caption/tooltip, review #3); the FAILED caption (§9) stays explicit.
- Tests: assertions check submission semantics only.
- README / live-test documentation.

`message_id` stays `None` for the WhatsApp connector (WhatsApp Web automation cannot reliably obtain a message ID; the field is optional).

### 8.1 Verification strategy (inside `PlaywrightTransport`, isolated)

- Primary: outbound bubble containing the exact message text appears in the chat.
- Secondary: absence of error/failure banner (e.g., "phone number shared via URL is invalid").
- Fallback: neither confirms within `send_timeout_s` → conservative `SendResult(success=False, error="Unable to verify submission")` — never a false positive.

**Selector design caution (review #2):** WhatsApp Web is a dynamic app — `_SELECTORS` must prefer robust, semantic locators (role/text/placeholder, Playwright Locator auto-waiting) over fragile generated CSS classes. Real-browser smoke (§16.1.3) is the mandatory validation; fake tests never prove selector fidelity.

### 8.2 Message-content test cases (exact-text DOM verification can vary for rendered messages)

Add unit tests (FakeBrowserTransport with a configurable rendered-bubble simulator) and note live coverage for: **Unicode, newline characters, emojis, repeated identical messages, long messages.** Exact-text matching against real rendered WhatsApp output for these is validated in the 8C browser smoke and live check, not assumed from unit tests.

---

## 9. Unknown-send-state invariant (explicit)

```
UNKNOWN SEND STATE  →  job marked FAILED  →  NEVER AUTOMATICALLY RETRIED
```

- If Enter is pressed and confirmation times out, the connector returns `SendResult(success=False, message_id=None, error="Send timed out after submission attempt; delivery status unknown. Not automatically retried.")`.
- The worker maps it to `FAILED` with `error_message` (existing behavior, §10).
- **UI/reporting warning:** campaign detail shows a caption when any job is `FAILED`: *"FAILED may mean the message failed to send OR that submission status is unknown (send timed out). Verify before re-sending to avoid duplicate messages."* This prevents operators from manually retrying and accidentally duplicating a delivered message.
- No retry/backoff is introduced. Retry/backoff stays out of scope (§16).

---

## 10. Mapping onto existing SENT/FAILED model

Verified semantics (checkout):
- `SendResult(success, message_id=None, error=None)` — `base.py:8-11`. Fields already support the Phase 8 mapping; **`base.py` is not modified**.
- Worker: `result.success → SENT (+ sent_at)`; else `FAILED (+ error_message)`; loop continues; campaign status re-read between jobs; RUNNING→COMPLETED only when no pending work (`campaign_worker.py:127-159`).
- `FAILED` already represents "failed **or uncertain**" in the existing model — **no new database status, no schema change.**

Session-loss handling (no retries): `send_message` stage 1 (`ensure_connection`) returns a controlled `SendResult(success=False, error="WhatsApp session not connected.")` when the state is not `CONNECTED` or the executor is dead; transport exceptions mid-send become controlled failures. The existing worker persists `FAILED`, continues to the next job, and honors the state machine. Covered by connector-level and worker-level tests.

---

## 11. Startup-failure handling (all controlled, never raw crashes)

| Condition | Detection | User-facing error |
|---|---|---|
| Playwright package missing | `ModuleNotFoundError` at first owner-thread import | "Playwright is not installed. Run: pip install playwright" |
| Chromium not installed | `playwright.Error` (`Executable doesn't exist`) | "Chromium not installed. Run: playwright install chromium" |
| Browser launch failure / context closed | `playwright.Error` | "Unable to launch browser." / "Browser closed unexpectedly." |
| Invalid/unavailable session directory | `PermissionError` / `OSError` | "Session directory is not usable: <path>" |
| WhatsApp Web unreachable / load timeout | `TimeoutError` | "WhatsApp Web unavailable. Check your network." |
| QR scan timeout | monitor (`check_login` polling loop) | "QR scan timed out." |
| Browser/owner-thread death | `BrowserSessionLost` | "WhatsApp session lost. Reconnect from Settings." |

All map to `ConnectionState.ERROR` + error string; full detail to logger only. **Settings UI:** `st.error(error())` with the Connect button still available; no raw traceback rendered.

---

## 12. Configuration changes (SIX new fields)

`app/config.py` (`AppSettings` + `load_settings()`) and `.env.example`:

| Field | Default | Purpose |
|---|---|---|
| `whatsapp_enabled` | `False` | Opt-in; keeps every existing environment deterministic |
| `whatsapp_headless` | `False` | **Experimental / unsupported in Phase 8 (review #3).** Phase 8 ships a **visible browser only** — WhatsApp Web QR login benefits from it. Headless session-reuse research is deferred out of scope; the field does **not** influence acceptance. If set, it is honored only when a session already exists and must first be validated against the current WhatsApp Web flow. |
| `whatsapp_session_dir` | `./storage/sessions/whatsapp` | Persistent Chromium profile; `ensure_storage_directories` extended to create it |
| `whatsapp_send_delay_seconds` | `5.0` | Worker throttling (not connector) |
| `whatsapp_connect_timeout_seconds` | `120` | QR/login wait bound |
| `whatsapp_send_timeout_seconds` | `45` | Per-send verification bound |

### Windows session-directory behavior

- Paths resolved via existing `config.resolve_path()` (relative → absolute from project root via `pathlib`; handles the space and OneDrive root in `C:\Users\asus\OneDrive\DTS\whatsappautomation for leads`).
- `ensure_storage_directories()` creates the dir with `mkdir(parents=True, exist_ok=True)`.
- Playwright persistent context: `chromium.launch_persistent_context(user_data_dir=str(path))` — executed on the owner thread only.

**Profile locking and security (review #2/#3 — hard):**
- `storage/sessions/` (incl. `storage/sessions/whatsapp/` and `storage/sessions/live-test/`) **must be listed in `.gitignore`** — the persistent profile holds WhatsApp authentication state. An acceptance test asserts the ignore rules exist (§15.8, §16.1).
- **At most one browser instance per session directory:** within one process the service singleton guarantees it; two separately launched processes sharing the same `whatsapp_session_dir` are **rejected with a controlled, user-facing error** — enforced by the process-level `SessionLock` (§12.1), never by hoping Playwright rejects the profile.
- A **profile-lock test** asserts: second `connect()` while `CONNECTING`/`CONNECTED` is refused and no duplicate profile launch occurs.
- Permission/`is-a-file` failures → controlled `ERROR` (§11).
- **No sensitive logging (review #3):** never log authentication state, cookies, local storage, QR image bytes, or message contents. Errors are summarized to `logger.error` with full detail; QR bytes are never written to logs or debug dumps. Debug screenshots/dumps, if ever added, must live under `storage/` (gitignored) and never capture QR/auth state.
- **Documented risk:** the project lives under OneDrive; a Chromium profile is many small files and sync can cause slowness/locks. Recommendation: if issues appear, set `WHATSAPP_SESSION_DIR` to a non-synced local path. Not a Phase 8 blocker.

### 12.1 `app/messaging/session_lock.py` (review #3 — P0)

Process-level exclusive lock on the WhatsApp session directory, so two application processes can never intentionally share one profile:

- File lock on `storage/sessions/whatsapp/.session.lock` — O_EXCL create / `msvcrt.locking` (Windows) — **not** a Python `threading.Lock` (that only protects threads in one process).
- API: `acquire(path) -> SessionLockHandle`; raises `SessionLockError(message)` (user-facing: "WhatsApp session directory is already in use by another application instance") when held; `handle.release()` idempotent. OS releases the lock automatically if the owning process dies.
- Owned by `WhatsAppService`: acquired in `connect()` before any browser work, released on `disconnect()`/shutdown/process end.
- Live tests acquire the lock on `storage/sessions/live-test/`, never the production dir (§16.2).

---

## 13. Assumption verification (done against the checkout — results)

| # | Assumption | Result |
|---|---|---|
| A1 | `MessageJob.phone` is E164 at every production entry point | **VERIFIED** — `csv_manager.py:78-98` normalizes to E164 (`phonenumbers`, region default "IN"); contacts and message snapshots flow from this; worker sends `job.phone` verbatim |
| A2 | `MockConnector.is_connected()` returns `True` | **VERIFIED** — `mock_connector.py:42-43`; mock-mode gate therefore passes by default |
| A3 | `SendResult` supports the proposed fields/semantics | **VERIFIED** — `base.py:8-11` (`success`, `message_id=None`, `error=None`); unchanged |
| A4 | `CampaignWorker` continues after `FAILED` | **VERIFIED** — `campaign_worker.py:135-144` continues the loop |
| A5 | `FAILED` persists `error_message` | **VERIFIED** — `campaign_worker.py:136-140` |
| A6 | `delay_between_sends` applied where the plan assumes | **VERIFIED** — `campaign_worker.py:46,51,143-144`; worker config, not connector |
| A7 | Streamlit AppTest can test the UI without importing/starting real Playwright | **VERIFIED (with plan mandate)** — no top-level `import playwright` exists anywhere; this plan requires lazy import inside the owner-thread factory. AppTest runs in mock mode (`whatsapp_enabled=False`). |
| A8 | Existing tests do not depend on the exact `CampaignService` constructor signature | **VERIFIED** — the only `inspect`/`signature` usage in tests is SQLAlchemy table inspection (`test_database_phase1.py:4,35`); adding optional kwargs is safe |

If any assumption is found false during implementation, stop and update this plan before coding (§15).

---

## 14. Phase 8A — WhatsApp Transport (browser-free core)

### 14.1 New components

1. **`app/messaging/connection_state.py`** (CREATE) — `ConnectionState` enum + `validate_transition` (state machine §5).
2. **`app/messaging/transport.py`** (CREATE) — `BrowserTransport` Protocol + `PlaywrightTransport`. All Playwright imports are **lazy** (inside `PlaywrightTransport` instantiation on the owner thread). All selectors in one `_SELECTORS` dict. Operations: `open`, `load_wa`, `capture_qr`, `is_logged_in`, `open_chat`, `is_chat_ready`, `type_message`, `send_and_verify`, `is_alive`, `close`. Selectors are implementation details subject to live verification (§8.1).
3. **`app/messaging/browser_executor.py`** (CREATE) — single-owner thread + FIFO queue (§3).
4. **`app/messaging/whatsapp_web_connector.py`** (MODIFY: 0 B) — `WhatsAppWebConnector(MessagingConnector)`; owns the executor; **translates** between `MessagingConnector` and `BrowserExecutor` (it does NOT own application state — §2.5); exposes `state` (read of the service-owned state it is told) and a `_digits` helper. Contract methods delegate to the executor: `connect()` submits `"connect"`, `is_connected()` returns cached `state == CONNECTED` (dead executor → `False`) — it **never pings per call**; a short `"ping"` is used only by an intentional periodic health check (review #2), `send_message()` submits `"send"`, `disconnect()` submits `"close"`.
   **Phone invariant (review #3 — item 20):** the connector **never performs a second regional normalization**. `worker → connector.phone` is already E164 (A1); the connector converts `E164 → digits only` (`_digits`) → WhatsApp Web navigation and nothing else. No silent reformatting of `+919876543210` vs `919876543210` vs `09876543210` — any non-E164 input is treated as a data error (controlled `SendResult(success=False, error="Invalid phone: not E164")`).
5. **`tests/fakes.py`** (CREATE) — `FakeBrowserTransport` (programmable: logged-in, QR, unsupported number, send timeout, mid-send disconnect, launch failure, crash/thread-death simulation, rendered-bubble simulator for message-content tests, recorded command sequence). Also `FakeTransportFactory`. No Playwright imports.
6. **`app/messaging/session_lock.py`** (CREATE — review #3, P0) — process-level exclusive lock on `whatsapp_session_dir`, §12.1. OS/process-level (file lock on `storage/sessions/whatsapp/.session.lock`, acquired O_EXCL / `msvcrt.locking` on Windows), **not** a Python `threading.Lock`. API: `acquire(path) -> SessionLockHandle` (raises `SessionLockError` with a user-facing message if already held), `handle.release()`. Released on normal shutdown; auto-released by the OS if the process dies.

### 14.2 Phase 8A tests (`tests/test_whatsapp_connector.py`, `tests/test_state_machine.py`, `tests/test_browser_executor.py`)

- State machine: all valid transitions; all prohibited transitions raise (asserted); `CONNECTING → CONNECTING` rejected; `QR_REQUIRED → QR_REQUIRED` no-op; RECOVERY_BLOCKED exit blocked (§5).
- Connector (via FakeBrowserTransport): phone helper + **E164-only invariant** (non-E164 → controlled error, no silent reformatting); connect (already-logged-in / QR-required / launch failure); send success (exact phone+message); unsupported number; send timeout; disconnected session; browser failure mid-send; `is_connected` false while ERROR/CONNECTING/dead; disconnect idempotent; `check_login` polling (login state flips during polling → QR_REQUIRED → CONNECTED); QR-wait timeout → ERROR.
- **Profile-lock:** second connect refused while CONNECTING/CONNECTED; no duplicate profile launch (§12).
- **Session lock (`tests/test_session_lock.py`):** acquire/release; second acquire (same or second process) → `SessionLockError` with user-facing message; release idempotent; lock auto-released when the holding handle is GC'd/process ends (§12.1).
- **Shutdown-timeout invariant (P0 #1):** a `shutdown(timeout_s)` that cannot confirm termination sets RECOVERY_BLOCKED; the service refuses to create a new executor/browser until restart — asserted via a fake transport whose `close()` blocks past the timeout (§3.7).
- Message content: Unicode, newlines, emojis, repeated identical messages, long messages (rendered-bubble simulator).
- Executor: FIFO ordering; **no send interleaving** (recorded sequence `open(A),type(A),send(A),open(B),type(B),send(B)`); caller-side timeout while in-flight command continues; queued-command cancellation on shutdown; result/exception propagation; owner-thread death → pending callers released with `BrowserSessionLost`; shutdown idempotent; shutdown waits for in-flight send.
- Shutdown/recovery: browser crashes unexpectedly; browser process exits; page closes; context closes; browser thread dies; connection attempt times out; disconnect during QR wait; disconnect during send (FIFO: send completes first); reconnect after browser crash; reconnect after ERROR; repeated connect/disconnect cycles. **Invariant:** browser failure → controlled ERROR → no application crash → reconnect remains possible (only after confirmed termination, §3.7).
- **Architecture/dependency enforcement (`tests/test_architecture.py`):** AST scan — no module-scope `import playwright`; forbidden import edges of §2.6 absent; `import app.main` succeeds in mock mode.

### 14.3 Phase 8A acceptance criteria

- All connector unit tests pass with `FakeBrowserTransport`; **no Playwright required**.
- All existing 87 tests pass unchanged.
- State-machine tests assert all valid + prohibited transitions + RECOVERY_BLOCKED.
- Concurrency/serialization tests pass (no interleaving, no shared Playwright object).
- No `import playwright` at module scope anywhere in `app/` (enforced by `tests/test_architecture.py`).

---

## 15. Phase 8B — Application Integration

### 15.1 `app/services/whatsapp_service.py` (MODIFY: 0 B)

- `class WhatsAppService`: holds `_connector: WhatsAppWebConnector | None`, `_state`, `_qr_image: bytes | None`, `_error: str | None`, `_op_token: int`, `_qr_generation: int`, `_executor_not_terminated: bool`, `_session_lock: SessionLockHandle | None`, `_lock: threading.Lock`. Module-level singleton `_SERVICE` + `get_whatsapp_service()`. **The service is the sole authority for application-level connection state (§2.5).**
- **Process-scoped; never in `st.session_state`.** `st.session_state` only holds transient UI flags (e.g., refresh triggers).
- Methods: `get_connector()` (lazy-create — service owns connector creation), `connect()` (synchronous browser startup, non-blocking human QR authentication: submits launch, returns at CONNECTED/QR_REQUIRED/ERROR; **refused** if already CONNECTING/CONNECTED, if RECOVERY_BLOCKED, or if `_session_lock` is not held), `disconnect()` (increments token + generation; submits `"close"`), `is_connected()`, `state()`, `qr_image()`, `error()`, `clear_error()`, `recovery_required()`.
- **Session lock (review #3 — P0):** `connect()` acquires `SessionLock.acquire(whatsapp_session_dir)` **before** any executor/browser work and holds the handle until `disconnect()`/shutdown/process end. A second process targeting the same profile gets a controlled `SessionLockError` ("WhatsApp session directory is already in use by another application instance") — never a raw Playwright crash.
- Login monitor (polling loop, review #2): after `QR_REQUIRED`, spawns a monitor thread that, while state stays `QR_REQUIRED` and within `whatsapp_connect_timeout_s`, repeatedly submits short `check_login` commands (plus periodic `capture_qr`) with a poll interval, applying results with a **token check** so a stale monitor cannot clobber a newer disconnect/connect, and a **generation check** so stale QR bytes cannot overwrite newer ones (§7.7).
- **Thread-safety model:** service `_lock` only guards service state + token (never browser ops). Browser serialization is the executor's FIFO queue. No double-locking; no shared Playwright object. Lock order (when a lock is used at all): service `_lock` alone — the connector/executor take no service locks.
- **Lock discipline (review #2 — explicit acceptance rule):** the service `_lock` is **never held while waiting on `executor.submit()`**. Pattern: acquire lock → capture state/token → release → submit browser command → acquire lock → apply result only if the token is still valid. A long Playwright op must never block the service lock; `state()`/`qr_image()` reads never block on the queue.

### 15.2 `app/messaging/factory.py` (CREATE)

```python
def create_connector(settings=None) -> MessagingConnector:
    settings = settings or load_settings()
    if not settings.whatsapp_enabled:
        return MockConnector()
    from app.services.whatsapp_service import get_whatsapp_service  # lazy; no cycle
    return get_whatsapp_service().get_connector()
```

Factory **selects only**; the service owns lifecycle + the shared instance (§2.3).

### 15.3 `app/services/campaign_service.py` (MODIFY, minimal)

`__init__` gains `connector: MessagingConnector | None = None` and `delay_between_sends: float = 0.0`:

```python
self._worker = worker or CampaignWorker(
    connector=connector or MockConnector(),
    message_repository=self._message_repository,
    campaign_repository=self._campaign_repository,
    delay_between_sends=delay_between_sends,
)
```

Defaults preserve every existing call site.

### 15.4 Production construction sites

- `app/ui/campaigns.py:13-14` (MODIFY, 1 line) — **one settings snapshot per invocation**:

  ```python
  def _get_campaign_service() -> CampaignService:
      settings = load_settings()
      return CampaignService(
          connector=create_connector(settings),
          delay_between_sends=settings.whatsapp_send_delay_seconds,
      )
  ```

- `app/ui/dashboard.py` (**NO CHANGE**) — verified `_get_service()` only reads `get_dashboard_metrics()` / `get_campaign_summaries()`; it never sends. **A read-only page must not initialize or access the WhatsApp browser session.** Dashboard keeps `CampaignService()` (Mock default).

### 15.5 `app/ui/settings.py` (MODIFY)

WhatsApp connection panel driven by `get_whatsapp_service()`: state badge (all five states), Connect button (disabled while `CONNECTING`/`CONNECTED` and while RECOVERY_BLOCKED), `st.image(qr_image())` while `QR_REQUIRED`, `st.error(error())` while `ERROR`, Disconnect button while `CONNECTED`, Refresh button (triggers rerun → polls state/QR), mock-mode caption "Mock connector active (WhatsApp disabled)". When RECOVERY_BLOCKED, render "Previous browser session could not be stopped safely. Restart the application before reconnecting." and disable Connect (§3.7). Storage/Database sections stay read-only. Settings submits commands via the service — it never touches browser objects.

### 15.6 `app/ui/campaign_detail.py` (MODIFY, small)

Gate Start/Resume on `create_connector(load_settings()).is_connected()`:

- **Mock mode (`whatsapp_enabled=False`):** `MockConnector().is_connected()` → `True` → Start/Resume behave exactly as today.
- **Enabled mode:** requires a real connected session; otherwise `st.warning("Connect WhatsApp on the Settings page before sending.")` and action buttons are not rendered.
- Add the FAILED-status caption (§9) in the job section.

### 15.7 Phase 8B tests

- `tests/test_whatsapp_service.py`: lazy init; connect lifecycle; QR image lifecycle (store → refresh on change → cleared on login/disconnect/error; stale QR never visible after CONNECTED; `capture_qr`→None persistence → ERROR); disconnect; token guards (old connect cannot overwrite newer disconnect); **QR generation guard** (a stale-generation refresh result never overwrites newer state); concurrency: connect+disconnect concurrently; disconnect while send in flight; two concurrent sends (serialized by executor); failure then new connection; rerun while CONNECTING (no duplicate launch); **profile-lock** (second connect refused → no duplicate session); **lock discipline** (a long fake command in flight does not block `state()`/`qr_image()`; no deadlock); **RECOVERY_BLOCKED** (shutdown timeout → no new executor/browser until restart).
- **Streamlit rerun-identity test (review #3 — P1):** AppTest reruns Settings/Campaigns repeatedly and asserts `get_whatsapp_service()` returns the same instance and connector/executor identity is unchanged across reruns — **reruns never create a new browser session**.
- `tests/test_session_lock.py`: see §14.2 (acquire/release/held → controlled error/idempotent release/OS auto-release).
- `tests/test_connector_factory.py`: disabled → `MockConnector`; enabled → shared `WhatsAppWebConnector` (same instance across calls); args from settings.
- `tests/test_whatsapp_ui.py` (AppTest, mock mode only — no Playwright import): Settings renders; all five states render; QR image renders (fake bytes); ERROR user-friendly; RECOVERY_BLOCKED shows "Restart the application" message; disconnected campaign Start/Resume blocked; connected Start/Resume rendered; mock caption shown.
- `tests/test_worker_session_loss.py`: worker-level session loss (first job SENT, next FAILED, campaign not COMPLETED, worker returns normally; `error_message` persisted); mock-mode Start allowed; enabled-mode Start blocked when disconnected.
- `tests/test_architecture.py`: §2.6 forbidden import edges + no module-scope `playwright` + `import app.main` OK without Playwright.

### 15.8 Phase 8B acceptance criteria

- **Mock mode remains behaviorally identical** (Start/Resume allowed, no browser involvement, all existing tests green).
- Enabled mode uses **one shared connector** across Settings + worker; Settings cannot create a duplicate browser session (second connect refused).
- Campaign sending uses the **same session** as Settings (both resolve the singleton connector).
- **Disconnect reliably blocks sending** (subsequent send → controlled FAILED; gate blocks Start).
- QR lifecycle invariants hold; stale QR never visible after CONNECTED.
- `app/ui/dashboard.py` untouched (read-only page rule).
- **Profile-lock:** second connect refused → no duplicate browser session; two processes sharing one session dir → controlled error, never a crash.
- **Lock discipline:** service `_lock` never held across an `executor.submit()` wait; state reads never block on the queue.
- **Session-directory security:** `storage/sessions/` ignored in `.gitignore` (asserted); profile auth state never committed.
- **Shutdown/recovery (P0 #1):** shutdown timeout → RECOVERY_BLOCKED + restart message; no replacement browser session is ever created while the old owner thread may live.
- **Streamlit rerun identity (P1 #6):** repeated reruns never produce a new connector/executor/browser (asserted).
- **Sole state authority (§2.5):** only the service mutates `ConnectionState`; connector/executor reports never write state directly.

---

## 16. Phase 8C — Verification

### 16.1 Completion criteria (Phase 8 is NOT marked COMPLETED on automated tests alone)

ALL of the following are required:
1. Full regression green (87 existing + new).
2. AppTest smoke (mock mode).
3. **Playwright browser startup/QR smoke** (real Chromium, developer-run; validates selectors against current WhatsApp Web UI, including Unicode/newline/emoji/long-message rendering).
4. **One controlled live send** (single message, §17).
5. **Session persistence after application restart** (manual/live only — never claimed from unit tests).
6. **Disconnect/reconnect** verification.
7. `graphify update .`
8. Documentation update (§19).
9. **Profile-lock + session-directory security verified:** second connect refused; two-process same-profile → controlled `SessionLockError`; `storage/sessions/` confirmed gitignored (review #2/#3).
10. **RECOVERY_BLOCKED path verified:** forced shutdown timeout shows the restart message and refuses a replacement session (fake-driven; §3.7).
11. **Streamlit rerun-identity verified:** repeated AppTest reruns keep connector/executor identity (review #3).
12. **Dependency-enforcement test green** (`tests/test_architecture.py`, §2.6).
13. Headless is **not** part of acceptance (visible-browser-only, review #3).

### 16.2 Live-safety boundary (hard)

- Automated tests must never send a real WhatsApp message. Live tests are `@pytest.mark.live` and require **both** `WHATSAPP_ENABLED=1` and `RUN_LIVE_WHATSAPP=1`; the live module `pytest.skip`s with an explicit message when the flag is absent (never fails CI, never auto-sends). A second guard asserts the flag inside the live fixture before any send.
- **Live tests never use the production session directory (review #3):** live tests point `WHATSAPP_SESSION_DIR` at `storage/sessions/live-test/` (a dedicated, gitignored, disposable profile) and acquire the `SessionLock` on that path — they can never take over the operator's real session.
- The manual procedure (§17) is the only path that sends real messages.

---

## 17. Manual / live verification procedure

1. `.venv\Scripts\pip install -r requirements.txt`; `.venv\Scripts\playwright install chromium`.
2. Set `WHATSAPP_ENABLED=1` and `RUN_LIVE_WHATSAPP=1`.
3. `streamlit run app/main.py`; open Settings → Connect.
4. Browser opens (owner thread); QR appears in Settings; scan with phone.
5. Confirm state → **CONNECTED**; QR cleared.
6. Create/queue a campaign with **exactly one** contact; Start.
7. Confirm the single job becomes **SENT** (submitted to WhatsApp Web) and the message arrives exactly once.
8. Restart the app; confirm Settings shows **CONNECTED** without re-scanning (session reuse). *(Manual/live criterion only.)*
9. Disconnect; confirm **DISCONNECTED** and Start is blocked.
10. Reconnect; confirm **CONNECTED** again.
11. Failures observed in steps 4–10 are recorded; selectors/strategy adjusted in `transport.py` only.

---

## 18. File-by-file change map

| File | Action | Responsibility | Why | Tests affected |
|---|---|---|---|---|
| `app/messaging/connection_state.py` | **CREATE** | `ConnectionState` enum + `validate_transition` | Shared state machine | `test_state_machine.py` |
| `app/messaging/transport.py` | **CREATE** | `BrowserTransport` Protocol + `PlaywrightTransport` (lazy import, `_SELECTORS`) | Transport seam; Playwright isolation | new |
| `app/messaging/browser_executor.py` | **CREATE** | Single owner thread + FIFO command queue; result/timeout/cancel/shutdown/death semantics | **Thread-safety fix (blocking issue)** | `test_browser_executor.py` |
| `app/messaging/session_lock.py` | **CREATE** | Process-level exclusive lock on the session dir (`SessionLock`, `SessionLockError`) | review #3 P0 — no two-process profile sharing | `test_session_lock.py` |
| `app/messaging/whatsapp_web_connector.py` | **MODIFY** (0 B) | `WhatsAppWebConnector(MessagingConnector)`; owns executor; `state`; `_digits`; `is_connected()` = cached state (never per-call ping) | Phase 8 core | `test_whatsapp_connector.py` |
| `app/messaging/factory.py` | **CREATE** | `create_connector(settings)` — selection only | Keeps selection out of service/UI | `test_connector_factory.py` |
| `app/services/whatsapp_service.py` | **MODIFY** (0 B) | `WhatsAppService` + singleton: lifecycle, token, QR/error state, monitor | Lifecycle owner | `test_whatsapp_service.py` |
| `app/services/campaign_service.py` | **MODIFY** (minimal) | `__init__` gains `connector` + `delay_between_sends` | DI injection; delay wiring | none existing; new DI test |
| `app/config.py` | **MODIFY** | SIX new `AppSettings` fields + env reads | Enable/configure WhatsApp | existing config tests stay green |
| `.env.example` | **MODIFY** | SIX documented keys | Parity with config | none |
| `.gitignore` | **MODIFY** | add `storage/sessions/` (incl. `storage/sessions/whatsapp/` and `storage/sessions/live-test/`) — persistent WhatsApp auth state must never be committed | review #2/#3 security | none |
| `app/ui/settings.py` | **MODIFY** | WhatsApp connection panel (state/QR/error/connect/disconnect/refresh) | 8B UI | `test_whatsapp_ui.py` |
| `app/ui/campaign_detail.py` | **MODIFY** (small) | Start/Resume gate; FAILED-status caption | Prevent sends on dead session; §9 warning | `test_whatsapp_ui.py` |
| `app/ui/campaigns.py` | **MODIFY** (1 line) | `_get_campaign_service()` — one settings snapshot, factory connector + delay | Composition root into Start/Resume | existing phase7 tests stay green |
| `app/ui/dashboard.py` | **NO CHANGE** | — | Read-only page must not initialize WhatsApp/browser | — |
| `requirements.txt` | **MODIFY** | add `playwright>=1.40,<2.0` | Real transport | none (CI-safe) |
| `app/worker/campaign_worker.py` | **NO CHANGE** | — | Contract + delay already sufficient | — |
| `app/messaging/base.py` | **NO CHANGE** | — | Contract invariant (hard rule) | — |
| `app/messaging/mock_connector.py` | **NO CHANGE** | — | Must remain for deterministic tests | — |
| `app/utils/phone.py` | **NO CHANGE** | stays 0 B | E164 guaranteed upstream (A1); `_digits` in the connector | — |
| `app/database/*`, `app/models/*` | **NO CHANGE** | — | No schema change | — |
| `app/main.py`, `app/ui/components/*` | **NO CHANGE** | — | Not needed | — |
| `tests/fakes.py` | **CREATE** | `FakeBrowserTransport` + `FakeTransportFactory` (crash/sequence/rendered-bubble simulators) | Test seam; no real Playwright | new |
| `tests/test_state_machine.py` | **CREATE** | connection-state transitions | §5 | new |
| `tests/test_browser_executor.py` | **CREATE** | queue/serialization/timeout/death/shutdown | §3 | new |
| `tests/test_whatsapp_connector.py` | **CREATE** | connector via fakes; message-content cases | — | new |
| `tests/test_whatsapp_service.py` | **CREATE** | service lifecycle + QR + concurrency + rerun-identity + RECOVERY_BLOCKED | — | new |
| `tests/test_session_lock.py` | **CREATE** | lock acquire/release/held → controlled error/idempotent/OS auto-release | §12.1 | new |
| `tests/test_architecture.py` | **CREATE** | forbidden import edges + no module-scope `playwright` + mock-mode import | §2.6 | new |
| `tests/test_connector_factory.py` | **CREATE** | factory selection; gating semantics | — | new |
| `tests/test_whatsapp_ui.py` | **CREATE** | AppTest (mock mode) | — | new |
| `tests/test_worker_session_loss.py` | **CREATE** | worker session-loss; gating | — | new |

---

## 19. Dependency, config, docs

- **Dependency:** `requirements.txt` + `playwright>=1.40,<2.0`; one-time `.venv\Scripts\playwright install chromium` (documented; manual/live only). No other new packages.
- **Docs after 8C completes:** `IMPLEMENTATION_STATUS.md` (Phase 8 → COMPLETED only after §16.1), `CURRENT_STATE.md`, `AI_HANDOFF.md` (new handoff: semantics terminology, live instructions, limitations — no retries, no delivery confirmation), `README.md` optional quick-start. `graphify update .`.

---

## 20. Hard implementation safety rules (point 15 of the review)

1. **Do not modify `app/messaging/base.py` or `app/worker/campaign_worker.py`** unless an implementation blocker is discovered and explicitly documented in this plan first.
2. **Do not weaken or delete existing tests.** The 87-test baseline must remain meaningful; Phase 8 proves DI, connector isolation, service lifecycle, session-loss, and UI gating with **new** tests.
3. **Do not introduce automatic retries.**
4. **Do not send real WhatsApp messages during automated tests** (§16.2); live tests use `storage/sessions/live-test/`, never the production session dir.
5. **Checkpoint after Phase 8A (STOP):** full `pytest`; static architecture check (`tests/test_architecture.py`); dependency-graph check; `git diff` review; `graphify update .`; manual architecture approval (§2–§5); only then proceed to 8B.
6. **Checkpoint before live testing:** full regression green + AppTest + browser smoke + explicit human sign-off, then §17 procedure.
7. **Never create a new `BrowserExecutor` until the previous owner thread is definitively terminated (review #3 — P0).** A shutdown timeout must never permit a replacement browser session → **RECOVERY_BLOCKED** + restart message (§3.7, asserted by tests).
8. **Acquire the process-level `SessionLock` before any browser work** when `whatsapp_enabled=True`; never rely on Playwright to reject a shared profile (§12.1).
9. **Only `WhatsAppService` mutates application-level connection state** — connector/executor/transport only report results (§2.5).
10. **Never log auth state, cookies, localStorage, QR image bytes, or message contents** (§12).

---

## 21. Out of scope (narrow scope)

Automatic retry/backoff (and any DB change for it); delivery/read receipts and message-ID capture; media, groups, multiple accounts/sessions; phone-region refactor (`"IN"` debt — separate); campaign-state redesign; durable distributed queue; authentication redesign; unrelated UI redesign; AI reply detection; bulk-rate optimization.

---

## 22. Implementation order

**8A:** `connection_state.py` → `session_lock.py` → `transport.py` → `browser_executor.py` → `whatsapp_web_connector.py` → `tests/fakes.py` → `test_state_machine.py` → `test_session_lock.py` → `test_browser_executor.py` → `test_whatsapp_connector.py` → `test_architecture.py` → **STOP checkpoint (§20.5)**.

**8B:** `config.py` + `.env.example` + `.gitignore` → `whatsapp_service.py` + `test_whatsapp_service.py` (incl. rerun-identity + RECOVERY_BLOCKED) → `factory.py` + `test_connector_factory.py` → `campaign_service.py` DI → `campaigns.py` composition root → `settings.py` panel → `campaign_detail.py` gate → `test_whatsapp_ui.py` + `test_worker_session_loss.py`.

**8C:** full regression → AppTest → `playwright install chromium` + browser startup/QR smoke → live checkpoint (§20.6) → §17 procedure → `graphify update .` → docs.

---

## 23. Required test categories (not a count — review #3)

Test count is **not** an acceptance criterion. The minimum required **categories** are:

state · executor · serialization (no send interleaving) · shutdown-timeout/RECOVERY_BLOCKED · crash/recovery · reconnect-after-termination · session locking · profile-lock · QR lifecycle · QR generation guard · service lifecycle · Streamlit rerun-identity · factory · UI (mock mode) · worker session-loss · security (gitignore/sensitive-logging) · dependency enforcement · live-safety (isolated dir). AppTest adds no browser requirement; live tests are skipped by default. Estimated total: 87 existing + ~38–45 new ≈ 125–132.

## 24. Verification commands

```powershell
.venv\Scripts\pytest                                            # 87 existing + new (categories §23)
.venv\Scripts\streamlit run app/main.py                         # boot + Settings panel
.venv\Scripts\playwright install chromium                       # one-time, manual/live only
$env:RUN_LIVE_WHATSAPP = "1"; $env:WHATSAPP_ENABLED = "1"; $env:WHATSAPP_SESSION_DIR = "storage/sessions/live-test"; .venv\Scripts\pytest -m live   # opt-in live, isolated dir
graphify update .                                               # keep knowledge graph current
```

---

## 25. Final verdict

```
PLANNING ONLY: COMPLETE
PRODUCTION FILES MODIFIED: 0
TEST FILES MODIFIED: 0
DOCUMENTATION FILES MODIFIED (other than this plan): 0
DEPENDENCIES INSTALLED: 0
CONFIGURATION CHANGED: 0

Blocking issue (Playwright thread ownership): RESOLVED via BrowserExecutor single-owner-thread model
Review #2 (check_login polling, connect() semantics, headless qualification, profile-locking, lock discipline): INCORPORATED
Review #3 (RECOVERY_BLOCKED on shutdown timeout, SessionLock, sole state authority, QR generation guard, rerun-identity, dependency-enforcement tests, headless deferred, live isolation): INCORPORATED
VERDICT: READY FOR IMPLEMENTATION (pending approval)
```
