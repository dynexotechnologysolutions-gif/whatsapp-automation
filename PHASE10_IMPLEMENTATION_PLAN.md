# PHASE 10 IMPLEMENTATION PLAN — Live WhatsApp Web Verification

Status: IMPLEMENTATION IN PROGRESS. 
Baseline: 225/225 tests passing.
Objective: Prove real-browser functionality and harden the environment for controlled production use.

## 1. Objectives
1.  **Driver Readiness**: Ensure `playwright` driver is installed (done).
2.  **Configuration**: Audit `TEST_WHATSAPP_NUMBER` and other settings (done).
3.  **Live Smoke Harness**: Implement `tests/test_phase10_live_smoke.py` (done).
4.  **Verification**: 
    - Real browser launch & login
    - QR lifecycle
    - Single live message send
    - Session reuse
    - Restart behavior (session directory)
    - Browser crash resilience

## 2. Environment Status
- Python 3.11.9
- `playwright` driver: Installed.
- Browser binaries: Chromium 1181 available.
- Environment: Development default (MESSAGING_PROVIDER=mock).

## 3. Test Harness Implementation
- `tests/test_phase10_live_smoke.py`:
  - `test_single_message_live`: Gated by `RUN_LIVE_WHATSAPP=1`. Uses real `WhatsAppService` to connect and send exactly one message to `TEST_WHATSAPP_NUMBER`.

## 4. Next Steps (Pending Approval for LIVE)
1. Run `pytest tests -q` to ensure baseline (225 passed) is maintained.
2. **Execute Live Verification (Manual Procedure, requires `RUN_LIVE_WHATSAPP=1`)**:
   - Manually scan QR in a developer-led session.
   - Run `pytest tests/test_phase10_live_smoke.py` with `RUN_LIVE_WHATSAPP=1` and `TEST_WHATSAPP_NUMBER` configured.
3. Validate session persistence by restarting the app/test.
4. Document findings in `PHASE10_VERIFICATION_REPORT.md`.

---
**This plan is implemented. Awaiting user signal to execute the live smoke test (`RUN_LIVE_WHATSAPP=1`).**
