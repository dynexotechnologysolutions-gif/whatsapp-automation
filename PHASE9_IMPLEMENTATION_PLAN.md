# PHASE 9 IMPLEMENTATION PLAN — Integration + End-to-End Verification

Status: PLANNING ONLY — approval required before any implementation. The integration suite is specified here, implemented under `tests/test_phase9_*.py`, and verified in `PHASE9_VERIFICATION_REPORT.md`. Phase 9 adds **no product features**: it proves the complete application works as an integrated system.
Revision: v1.

---

## 1. Executive Verdict

Phase 8 delivered the WhatsApp Web connector, the browser-executor single-owner model, the service singleton, the process session lock, and unit-level coverage of each. Phase 9 exists because unit coverage does not prove that **the parts cooperate**. The mandate is:

> Write a comprehensive test suite covering integration + E2E flows across the full application — campaign -> CSV -> template -> message jobs -> worker -> connector -> executor -> transport -> SENT -> COMPLETED, plus settings, UI pages, lifecycle, failure, concurrency, idempotency, and restart simulation.

Phase 9 therefore builds a **browserless integration harness**: the real application chain (repositories, services, worker, `WhatsAppWebConnector`, `BrowserExecutor`) driven through `FakeBrowserTransport`, plus AppTest UI smokes in mock and QR modes, plus database restart/lifecycle verification on real SQLite files. No Playwright is required; nothing in the product source is stubbed or mocked. The only fake is the browser seam (`tests/fakes.py`), the same seam Phase 8 introduced.

### Verified facts from the checkout (this plan depends on them)

- `app/messaging/whatsapp_web_connector.py` + `app/services/whatsapp_service.py` exist (Phase 8); `tests/fakes.py` provides `FakeBrowserTransport` / `FakeTransportFactory`.
- `CampaignService.__init__` already accepts `connector` and `delay_between_sends` (Phase 8, `campaign_service.py:103-104`).
- `CampaignWorker` re-reads persisted campaign status between jobs and only processes `RUNNING` campaigns (`campaign_worker.py:103-113`); it never re-renders templates (sends `job.message` snapshots).
- `MessageRepository.list_by_campaign` eager-loads `campaign`, `contact`, `template`; `CampaignRepository` did **not** eager-load `Campaign.template`, which crashes the campaign-detail page at `campaign_detail.py:136` (`DetachedInstanceError`). This is a genuine integration defect that Phase 9 UI testing surfaced (§5).
- `MessageJob.phone` is E164 at every production entry point (Phase 2/8 verified); the connector strips `+` via `_digits`.
- Streamlit AppTest supports `st.badge`, `st.metric`, `st.dataframe`, `st.image`, `st.number_input` (verified against installed 1.61.1); `at.badge` is not exposed but page rendering is exception-free.
- Storage dirs and a default `storage/app.db` already exist; Phase 9 tests use `tmp_path` SQLite files only.

---

## 2. Objective and boundaries

**Prove the integrated system end-to-end without a browser.** Concretely:

| Claim to prove | How |
|---|---|
| Campaign → CSV → template → jobs → worker → connector → executor → transport → SENT → COMPLETED | Full chain on a real temp SQLite DB with `WhatsAppWebConnector` + `FakeBrowserTransport` |
| Settings/UI pages render against the real service singleton (mock + QR) | Streamlit AppTest in mock mode and with a `WhatsAppService` in `QR_REQUIRED` |
| Lifecycle: connect/pause/resume/stop, session lock, disconnect, failure recovery | `WhatsAppService` + real connector + fake transport |
| Concurrency: FIFO sends, no interleaving, no service-lock blocking | Threaded tests on the real executor |
| Idempotency + snapshot immutability | SENT never re-sent; template edit after queueing changes nothing |
| Restart survival | Reopen the same SQLite file with a brand-new engine; assert full terminal state |

**Non-goals (explicitly out of scope, not automated):**
- A true `subprocess` app restart (approximated by the service-lifecycle and fresh-engine tests, §4.11/§4.16).
- A real Chromium send / QR scan / session reuse — live-only (Phase 8 §17 manual procedure).
- Any product change beyond the single `CampaignRepository` eager-load fix (§5).
- New product features, schema changes, or dependency changes.

**No mock enters the system under test.** `tests/fakes.py` replaces only the browser transport, exactly as in Phase 8. Repositories, services, worker, connector, executor, state machine, and DB are all real.

---

## 3. Test-suite architecture

```
tests/fakes.py                                  — FakeBrowserTransport (+ fail_open/send_error/send_session_lost
                                                  delays, call recording), FakeTransportFactory (one shared
                                                  transport), FreshTransportFactory (new transport per call),
                                                  ScriptedBrowserTransport (per-phone fail/session-loss)
tests/test_phase9_browser_integration.py        — executor ops reach the transport, FIFO/no-interleave,
                                                  session loss → dead, shutdown idempotent, caller-timeout
                                                  does not cancel in-flight command
tests/test_phase9_connector_integration.py      — connector ↔ executor translation, E164-only, lazy connect,
                                                  conservative no-retry failure, reconnect with fresh executor
tests/test_phase9_whatsapp_service_integration.py — service ↔ connector lifecycle, session lock ownership,
                                                  QR lifecycle, monitor/check_login, lock discipline, singleton,
                                                  shutdown-timeout → RECOVERY_BLOCKED
tests/test_phase9_campaign_integration.py       — the E2E chain, snapshot immutability, failure isolation,
                                                  session loss mid-send, pause/resume, stop, campaign isolation,
                                                  idempotency
tests/test_phase9_ui_integration.py             — Settings mock + QR smokes, campaign-detail start/pause/resume
                                                  via AppTest against the real CampaignService
tests/test_phase9_database_lifecycle.py         — schema/index/FK invariants, persistence across engine
                                                  recreation, restart preserves COMPLETED + SENT, engine caches
                                                  bounded, WhatsApp session dir untouched by DB lifecycle
```

### 3.1 Shared-transport rule

`FakeTransportFactory` returns the **same** transport object every call. Because `WhatsAppWebConnector.fresh()` reuses the factory, a "fresh" connector after a disconnect shares the fake browser. Tests that must model a genuinely new browser use `FreshTransportFactory` (`factory.created` records each new transport). Tests that reuse a shared transport after failure must clear the programmed fault (`transport.fail_open = None`), mirroring the real world where `fresh()` gets a brand-new Chromium.

---

## 4. Section-by-section test matrix

Maps the mandate's sections to concrete tests. Every section listed here has passing tests; see `PHASE9_VERIFICATION_REPORT.md` for the run evidence.

| § | Mandate | Tests |
|---|---|---|
| 4.1 | Campaign → CSV → template → jobs → worker → connector → executor → transport → SENT → COMPLETED | `test_e2e_full_campaign_chain` — asserts exact persisted snapshots, E164 digit stripping, exact `open_chat`/`type_message` sequence, `SENT` + `sent_at`, `COMPLETED` + timestamps |
| 4.2 | Settings + WhatsApp state at the UI boundary | `test_whatsapp_state_retrievable_at_ui_boundary`, `test_settings_mock_mode_smoke`, `test_settings_qr_mode_smoke` (QR `st.image` rendered from real service) |
| 4.3 | All UI pages render / navigation | `test_all_ui_pages_import_cleanly`, `test_navigation_page_names`, `test_settings_state_labels_cover_every_state` |
| 4.4 | Lifecycle: DRAFT→READY→RUNNING→(PAUSED→RUNNING)→COMPLETED, STOP | `test_campaign_detail_ui_start_pause_resume_controls` (AppTest), `test_pause_resume_e2e`, `test_stop_e2e`, `test_connection_lifecycle_covers_connecting_state` |
| 4.5 | Failure: connector failure → FAILED, error persisted, campaign completes | `test_failure_e2e_isolation_and_error_persistence` |
| 4.6 | Session loss: mid-send → FAILED + dead executor, no resend, no corruption | `test_browser_session_loss_e2e_no_resend_and_consistent_state`, `test_session_loss_translated_to_failure_and_error_state` |
| 4.7 | Concurrency: FIFO, no interleaving, sends serialized | `test_multiple_sends_execute_fifo_without_interleaving`, `test_caller_timeout_does_not_cancel_inflight_command`, `test_service_reads_do_not_block_during_inflight_send` |
| 4.8 | Idempotency: SENT never re-sent; template edit changes nothing sent | `test_idempotency_e2e`, `test_message_snapshot_survives_template_edit` |
| 4.9 | Isolation: campaign A/B jobs never mix; one failing job doesn't stop others | `test_campaign_isolation_e2e`, `test_failure_e2e_isolation_and_error_persistence` |
| 4.10 | Connector translation correctness (E164, lazy connect, no retry) | `test_connector_send_message_requires_e164`, `test_connector_send_message_is_lazy_connect`, `test_controlled_timeout_error_translates_to_failure`, `test_send_exact_values_reach_transport` |
| 4.11 | Service lifecycle ≈ process restart; reconnect uses fresh executor, never reuses a dead one | `test_service_lifecycle_equivalent_of_process_restart`, `test_reconnect_uses_fresh_executor_and_never_reuses_old`, `test_executor_does_not_self_recover_but_new_executor_reconnects` |
| 4.12 | Session lock: exclusive ownership, released on disconnect, second service refused | `test_session_lock_held_while_connected_and_released_on_disconnect`, `test_second_service_cannot_take_ownership`, `test_lock_released_after_failure_then_reacquired` |
| 4.13 | Single browser session / rerun identity | `test_all_callers_share_single_browser_session`, `test_singleton_never_creates_duplicate_sessions_on_rerun`, `test_repeated_connect_is_safe_and_keeps_single_executor` |
| 4.14 | Lock discipline: no deadlock, reads never block on browser commands | `test_connect_does_not_deadlock_on_service_lock`, `test_service_reads_do_not_block_during_inflight_send` |
| 4.15 | QR lifecycle: QR shown, cleared on login/disconnect, stale never retained | `test_qr_login_then_authenticated`, `test_connection_lifecycle_covers_connecting_state`, `test_stale_qr_cleared_on_disconnect_and_reconnect_safe` |
| 4.16 | Database survives restarts; data/indexes persist; FK enforced; caches bounded; session dir untouched | `test_phase9_database_lifecycle.py` (7 tests) |
| 4.17 | Shutdown-timeout → RECOVERY_BLOCKED, restart message, no replacement session | `test_shutdown_timeout_flows_to_disconnect_and_blocks_recovery`, `test_shutdown_timeout_env_maps_to_settings` |

---

## 5. The single source change Phase 9 requires

Phase 9 UI testing surfaced a real defect that unit tests could not: the campaign-detail page accesses `campaign.template` (a lazy relationship) on a `Campaign` instance whose repository session is already closed, producing `DetachedInstanceError` — the shipped page crashes on every load. Fix (behavior-preserving, no semantics change):

- `app/repositories/campaign_repository.py` — `get_by_id`, `get_by_name`, `list`, `update` now query with `selectinload(Campaign.template)`.

This is an **integration fix, not a feature**: the returned objects carry the same columns; only the previously-crashing `template` attribute is now loaded. Phase 1–7 behavior, the worker, the state machine, and all existing tests are unchanged (verified: 225 pass). Documented here and in the report so it is a deliberate, auditable change, not an accidental one.

---

## 6. Acceptance criteria

1. All Phase 9 tests pass without Playwright installed or launched.
2. Full existing suite stays green (225 passing at completion).
3. Every mandate section (§4) has at least one automated test.
4. No product change beyond the §5 fix; no test weakens an existing assertion.
5. Fakes replace only the browser transport; the chain under test is real end-to-end.
6. `pytest --collect-only` enumerates the suite without import errors.

---

## 7. File-by-file change map

| File | Action | Responsibility |
|---|---|---|
| `tests/fakes.py` | MODIFY | `send_error`/`fail_open`/delays on `FakeBrowserTransport`; add `FreshTransportFactory`, `ScriptedBrowserTransport` |
| `tests/test_phase9_browser_integration.py` | CREATE | Executor ↔ transport integration (§4.1, 4.7, 4.11) |
| `tests/test_phase9_connector_integration.py` | CREATE | Connector ↔ executor translation (§4.10, 4.6) |
| `tests/test_phase9_whatsapp_service_integration.py` | CREATE | Service ↔ connector lifecycle, lock, QR, singleton (§4.11–4.15, 4.17) |
| `tests/test_phase9_campaign_integration.py` | CREATE | Full E2E chain + failure/isolation/idempotency/pause/stop (§4.1, 4.4–4.9) |
| `tests/test_phase9_ui_integration.py` | CREATE | Settings + campaign-detail UI smokes (§4.2–4.4) |
| `tests/test_phase9_database_lifecycle.py` | CREATE | DB restart/lifecycle (§4.16) |
| `app/repositories/campaign_repository.py` | MODIFY (§5) | Eager-load `Campaign.template` (fixes detail-page crash) |
| `PHASE9_VERIFICATION_REPORT.md` | CREATE | Evidence of execution |
