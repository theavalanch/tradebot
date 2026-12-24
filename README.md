# Acebot — Multi-User MT5 Trading Platform

Acebot is a multi-user trading platform with a React frontend, FastAPI backend, PostgreSQL persistence, AI analysis and MetaTrader 5 integration.

## Hybrid trading direction

Acebot is designed to support both user-approved manual execution and risk-gated automatic trading. Both modes will use one durable execution pipeline and a Windows connector running beside the user's MT5 desktop terminal.

## First implementation milestone in this branch

- Added connector-device registration with one-time generated token storage (only the SHA-256 token hash is stored).
- Added connector heartbeat and MT5 account identity verification.
- Added durable execution-command and connector-device database models plus Alembic migration `002_connector_execution`.
- Added authenticated connector command polling, command expiry, execution-result reporting and user-facing connector status.
- Added an execution-queue service helper that only enqueues for an online connector.
- Added a Windows connector bootstrap that reports MT5 terminal/account health.
- Kept live order execution deliberately disabled in the connector. The order adapter, complete legacy-route refactor, UI controls, background offline-alert scheduler and full integration tests are not yet complete.

## Local development

Backend:

```bash
cd backend
python -m venv .venv
# Activate the environment, then:
pip install -r requirements.txt
alembic upgrade head
uvicorn app.main:app --reload
```

Frontend:

```bash
cd frontend
npm install
npm run dev
```

Windows connector setup is documented in `mt5_connector/README.md`.

## Safety and deployment

Live execution must remain disabled until the connector order adapter has passed MT5 demo-account tests, duplicate-command tests, disconnect/reconnect tests, broker-result reconciliation and risk-limit tests. The cloud backend must not be treated as an MT5 terminal host. Each user needs an online Windows computer running MT5 and the connector for active execution without a central VPS.
