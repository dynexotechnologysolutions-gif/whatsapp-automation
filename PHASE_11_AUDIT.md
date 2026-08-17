# Phase 11 Audit — Production Hardening

## 1. Current Architecture

### Actual Dependency Diagram

```
Streamlit UI
  ├── app/ui/dashboard.py
  ├── app/ui/campaigns.py
  ├── app/ui/campaign_detail.py
  ├── app/ui/templates.py
  └── app/ui/settings.py
         │
         ▼
Application Services
  ├── CampaignService (app/services/campaign_service.py)
  │     ├── CSVService
  │     ├── TemplateService
  │     └── CampaignWorker (app/worker/campaign_worker.py)
  │           │
  │           ▼
  │     MessagingConnector (ABC) (app/messaging/base.py)
  │           │
  │     ┌─────┴──────────────────┐
  │     │                        │
  │     ▼                        ▼
  │ MockConnector      WhatsAppWebConnector
  │                      (app/messaging/whatsapp_web_connector.py)
  │                           │
  │                           ▼
  │                    BrowserExecutor
  │                    (app/messaging/browser_executor.py)
  │                    Single-owner thread + FIFO queue
  │                           │
  │                           ▼
  │                    BrowserTransport (Protocol)
  │                           │
  │                    ┌──────┴──────┐
  │                    │             │
  │                    ▼             ▼
  │              PlaywrightTransport  FakeBrowserTransport (tests)
  │              (app/messaging/transport.py)
  │                    │
  │                    ▼
  │              Chromium + WhatsApp Web
  │
  └── WhatsAppService (app/services/whatsapp_service.py)
        │  Module-level singleton
        │  Sole connection-state authority
        │  SessionLock acquisition/release
        │  Login monitor thread
        ▼
  SessionLock (app/messaging/session_lock.py)
        │  Process-level file lock
        ▼
  Session directory (./storage/sessions/whatsapp)
```

### Component Responsibilities

| Component | Responsibility | Owner | Thread | Persistence |
|---|---|---|---|---|
| UI | Presentation, user interaction | Streamlit reruns | Main thread | None |
| CampaignService | Campaign orchestration, worker creation | Service layer | Caller thread | None |
| CampaignWorker | Process PENDING jobs, state transitions | Worker | Daemon thread per campaign | None |
| MessagingConnector | Stable sending interface | ABC | N/A | None |
| MockConnector | Deterministic fake transport | Tests/Dev | Caller thread | None |
| WhatsAppWebConnector | Connector implementation, executor lifecycle | WhatsAppService | Calls executor | None |
| BrowserExecutor | Single-owner thread, FIFO queue, command execution | WhatsAppWebConnector | Owner thread (`whatsapp-browser`) | None |
| BrowserTransport | Browser operations protocol | BrowserExecutor owner thread | Owner thread | None |
| PlaywrightTransport | Real Chromium automation | BrowserExecutor owner thread | Owner thread | Session dir |
| WhatsAppService | Connection state authority, singleton, session lock | Process singleton | Monitor thread (`whatsapp-login-monitor`) | Session dir lock |
| SessionLock | Process-level exclusive lock on session dir | OS/file lock | N/A | Lock file |
| ConnectionState | State machine enum + transitions | WhatsAppService | N/A | None |
| Repositories | CRUD, queries | Services | Caller thread | SQLite |
| Database | Engine/session factory, LRU cache | App startup | Main thread | SQLite file |
| Config | Settings + env vars | App startup | Main thread | None |

## 2. Campaign Lifecycle

### Implemented States

```
DRAFT → READY → RUNNING ⇄ PAUSED
       RUNNING → COMPLETED (terminal)
       RUNNING → STOPPED
       PAUSED → STOPPED
       STOPPED → READY (re-queue)
```

### State Transitions (from code)

| From | To | Trigger |
|---|---|---|
| DRAFT | READY | queue_campaign() |
| READY | RUNNING | start_campaign() |
| READY | STOPPED | stop_campaign() |
| RUNNING | PAUSED | pause_campaign() |
| RUNNING | STOPPED | stop_campaign() |
| RUNNING | COMPLETED | Worker auto-transition when no pending work |
| PAUSED | RUNNING | resume_campaign() |
| PAUSED | STOPPED | stop_campaign() |
| STOPPED | READY | queue_campaign() |
| COMPLETED | (none) | Terminal |

### Missing States
- No FAILED state for campaigns (only MessageJob has FAILED)
- No RECOVERING state for restart recovery
- No SCHEDULED state for future runs

## 3. Message Lifecycle

### Implemented MessageJob States

```
PENDING → QUEUED → SENDING → SENT
                        → FAILED
                        → SKIPPED
                        → CANCELLED
```

### State Meanings

| State | Meaning |
|---|---|
| PENDING | Job created, not yet started |
| QUEUED | Campaign is READY, worker not yet started |
| SENDING | Worker is currently processing this job |
| SENT | Successfully delivered |
| FAILED | Send failed (transport error, session loss, timeout) |
| SKIPPED | Campaign paused/stopped before job started |
| CANCELLED | Job cancelled (not currently used by worker) |

### Missing States
- No RETRY state
- No UNKNOWN state for ambiguous send results
- No DELIVERED state (WhatsApp read receipt not tracked)

## 4. Connection Lifecycle

### Implemented ConnectionState

```
DISCONNECTED → CONNECTING → CONNECTED
                          → QR_REQUIRED
                          → ERROR
CONNECTING → DISCONNECTED (abort)
QR_REQUIRED → CONNECTED
QR_REQUIRED → ERROR
QR_REQUIRED → DISCONNECTED
CONNECTED → DISCONNECTED
CONNECTED → ERROR
ERROR → CONNECTING
ERROR → DISCONNECTED
```

### Service-Level Tracking

| State | Description |
|---|---|
| DISCONNECTED | No browser session |
| CONNECTING | Browser launch in progress |
| CONNECTED | Authenticated and ready to send |
| QR_REQUIRED | QR code available, waiting for scan |
| ERROR | Connection/authentication failure |
| RECOVERY_BLOCKED | Browser thread could not be stopped; restart required |

Note: RECOVERY_BLOCKED is tracked via `WhatsAppService._executor_not_terminated` and `recovery_required()`, but is NOT a `ConnectionState` enum value.

## 5. Failure Points

### Identified Failure Points

| # | Failure Point | Current Behavior | Severity |
|---|---|---|---|
| 1 | Browser crash | Executor marks dead, all pending callers get BrowserSessionLost, job marked FAILED | P1 |
| 2 | Playwright timeout | Send returns UNKNOWN failure, job marked FAILED | P1 |
| 3 | WhatsApp Web DOM change | Selectors fail, transport raises TransportSessionLost, job marked FAILED | P1 |
| 4 | Network interruption | Page load/send timeout, job marked FAILED | P1 |
| 5 | Session expiration | is_logged_in() returns False, requires re-auth | P1 |
| 6 | Authentication loss | QR required or ERROR state | P1 |
| 7 | Connection loss during campaign | Executor dead, remaining jobs FAILED with "session lost" | P1 |
| 8 | Message submission timeout | UNKNOWN result, job marked FAILED, NO RETRY | P0 |
| 9 | Worker thread failure | Daemon thread killed, campaign stays RUNNING | P1 |
| 10 | Application shutdown | Daemon threads killed abruptly, no graceful cleanup | P2 |
| 11 | Database failure | Exception propagates, transaction rolled back | P1 |
| 12 | Duplicate job execution | Protected by SENT status check + unique constraint | P0 (protected) |
| 13 | Stale RUNNING campaign | No recovery mechanism; campaign stuck RUNNING after crash | P1 |
| 14 | Process restart | Daemon threads die, executor/browser abandoned | P1 |
| 15 | Session directory lock held by dead process | OS auto-releases file lock | P2 (handled) |
| 16 | Multiple reconnect attempts | Service lock prevents concurrent connect() calls | P2 (protected) |
| 17 | Shutdown timeout exceeded | RECOVERY_BLOCKED, reconnect refused until restart | P1 |

### Failure Points NOT Currently Possible

| Failure | Why Not Possible |
|---|---|
| Playwright object shared across threads | Single-owner thread model |
| Send interleaving | FIFO queue + composite send op |
| Duplicate browser instances | Service singleton + SessionLock |
| Infinite reconnect loop | Token-based connect guard |
| State corruption mid-send | Worker re-reads campaign status between jobs |
