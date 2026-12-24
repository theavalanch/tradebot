# Acebot — Hybrid MT5 Trading Architecture

## Product goal

Acebot supports both manual trade approval and risk-gated automatic trading. The cloud control plane manages users, AI analysis, permissions, risk settings, proposals, durable commands and audit history. A Windows connector running beside each user's MetaTrader 5 desktop terminal is responsible for MT5 communication and order execution.

## Initial no-VPS deployment

```text
React + TypeScript frontend (Vercel)
              |
          HTTPS / WSS
              |
FastAPI control plane (Render)
  |           |             |
PostgreSQL  Redis       AI / Risk engine
  |
Durable execution commands
              |
       Outbound HTTPS
              |
User's Windows PC: Acebot connector + MT5 terminal
              |
          Broker MT5
```

The owner's computer does not need to remain online for other users to access the website. Each user who wants active MT5 execution must keep their own Windows computer, MT5 terminal and Acebot connector online. If all user computers are off, active MT5 execution requires an always-on Windows host, normally a paid VPS. Vercel and ordinary Linux serverless functions cannot host the official Windows MT5 IPC integration.

## Trading modes

- `APPROVAL_MODE`: a trade proposal requires explicit user approval before an approved-order command can be queued.
- `AUTO_TRADE`: qualifying signals may be queued only after user-specific risk checks.
- `PAUSE_TRADING`, `VIEW_ONLY`, `SIGNAL_MODE`, emergency stop or a disconnected connector block execution as applicable.

Both modes must use the same durable command queue and connector. Commands are short-lived, tied to a user and MT5 account, and must be idempotent. The connector reports broker results; a timeout must be reconciled before any retry to prevent duplicate positions.

## Connector disconnection policy

A stale heartbeat marks the connector offline, pauses new entries and raises a user-facing alert. On reconnect, Acebot verifies the connector and broker account identity, synchronizes account/position state and reconciles in-flight commands. It must expire or revalidate stale proposals and commands before resuming. It must not blindly replay queued orders. Existing broker-side SL/TP may remain active while the connector is offline, but active AI monitoring and remote management are unavailable.

## Security requirements

- Connector tokens are random, shown once and stored server-side only as SHA-256 hashes.
- Connector traffic is outbound HTTPS; no inbound router ports are required.
- Connector identity is bound to one Acebot user and MT5 account.
- Broker credentials should remain in the user's local MT5 terminal for this architecture.
- All API operations enforce tenant ownership.
- PostgreSQL is the source of truth for execution commands; Redis is not the only queue store.
- Live trading remains disabled until the connector order adapter and risk pipeline pass demo-account and failure-mode tests.

## Implementation status in this repository

### Added in this milestone

- Connector-device and execution-command database models.
- Alembic migration `002_connector_execution`.
- One-time connector registration and hashed-token authentication.
- Connector heartbeat and MT5 account identity verification.
- Connector status endpoint with stale-heartbeat detection and disconnect alert text.
- Command polling with expiry, permission-mode and emergency-stop gates.
- Execution result reporting and duplicate-report handling.
- Execution queue helper requiring an online connector.
- Local MT5 account registration endpoint that does not transmit broker passwords to the cloud.
- Windows connector bootstrap for terminal/account health reporting.

### Still required before trading is enabled

- Move every legacy MT5 operation out of cloud API routes and the cloud trade-monitor process.
- Implement the connector's actual order/position adapter and safe command lease/reconciliation logic.
- Connect manual approval and automatic signal workflows to the durable queue.
- Add a background heartbeat monitor and reliable notification delivery.
- Add UI controls for connector setup, manual/automatic mode, risk limits and alerts.
- Add end-to-end tests, Windows packaging and MT5 demo-account validation.

The connector in the current milestone deliberately does not place orders. Do not enable live trading based on the presence of the new API endpoints alone.
