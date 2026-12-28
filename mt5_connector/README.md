# Acebot Windows MT5 Connector

The Windows connector links a local MetaTrader 5 desktop terminal to the Acebot cloud backend over outbound HTTPS.

## Capabilities

- **Connector authentication:** Verifies its one-time bearer token (`GET /api/connector/verify`) and enforces matching MT5 `login` and `server` on every heartbeat (`POST /api/connector/heartbeat`).
- **Demo & live account telemetry:** Streams balance, equity, free/used margin, open positions, recent closed deals, and multi-timeframe market data (`ACEBOT_SYMBOLS`) for both demo and live accounts.
- **Demo-only order & position execution (opt-in):** When `ACEBOT_ENABLE_ORDER_EXECUTION=true` **and** the connected MT5 terminal is in **demo** mode (`ACCOUNT_TRADE_MODE_DEMO`), the connector executes `PLACE_APPROVED_ORDER`, `PLACE_AUTO_ORDER`, `CLOSE_POSITION`, `MODIFY_SL_TP`, `MOVE_BREAKEVEN`, and `SYNC_POSITIONS` commands.
- **Partial-fill & uncertain-execution reconciliation:** Reports `PARTIALLY_FILLED` with actual `filled_volume` and never blindly retries uncertain `order_send` outcomes; reconciles against live MT5 positions and deal history (`ACEBOT-<command_id>` comment prefix) via `POST /api/connector/reconcile`.
- **Live-account safety:** Live MT5 accounts (`ACCOUNT_TRADE_MODE_REAL`) remain strictly **read-only (`ANALYSIS_ONLY`)**; order execution on live accounts is rejected by both the backend and the connector.

## Setup

1. Install Python 3.11 or 3.12 on the Windows computer running the MetaTrader 5 desktop terminal.
2. Open MT5 and sign in to the demo (or read-only live) account you registered in Acebot.
3. In PowerShell, enter `mt5_connector` and create a virtual environment:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```
4. Copy `.env.example` to `.env`, set `ACEBOT_API_URL` and `ACEBOT_CONNECTOR_TOKEN`, and set `ACEBOT_ENABLE_ORDER_EXECUTION=true` **only** when testing on a demo account.
5. Run the connector:
   ```powershell
   python main.py
   ```

Keep `.env` private and never commit `ACEBOT_CONNECTOR_TOKEN` to GitHub.

## Verification Status

- Automated backend and connector unit tests pass using a **mocked** `MetaTrader5` module (`backend/tests/test_windows_connector.py` and `backend/tests/test_connector_pipeline.py`).
- **Live MT5 desktop terminal validation is still required:** Before trusting automated demo execution, run `python main.py` against an active Windows MT5 demo terminal, place a small test trade in `MANUAL` mode, verify partial/full fill reporting and position sync, and confirm `reconcile_order` against real broker deal history.
