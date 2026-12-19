# Northstar AI — Multi-User Trading SaaS Platform Architecture

## 1. System Overview & Infrastructure

Northstar AI is a multi-tenant, 24/7 online AI trading SaaS platform that connects users' personal MetaTrader 5 (MT5) accounts to an institutional-grade multi-asset analysis, risk management, and execution engine.

```
┌──────────────────────────────────────────────────────────────────────────────┐
│                         CLOUD HOSTING (24/7 ONLINE)                          │
│                                                                              │
│  ┌──────────────────────┐       HTTPS / WSS        ┌──────────────────────┐  │
│  │   React + TypeScript │ ◄──────────────────────► │  FastAPI Backend     │  │
│  │   Tailwind CSS SPA   │   REST + JWT + WS        │  Auth / RBAC / Risk  │  │
│  └──────────────────────┘                          │  AI Engine / Backtest│  │
│                                                    └──────────┬───────────┘  │
│                                                               │              │
│                         ┌─────────────────────────┬───────────┴──────────┐   │
│                         ▼                         ▼                      ▼   │
│              ┌────────────────────┐    ┌────────────────────┐  ┌───────────┐ │
│              │    PostgreSQL      │    │       Redis        │  │  Alembic  │ │
│              │  Multi-Tenant DB   │    │ Cache / PubSub /   │  │Migrations │ │
│              │  (Encrypted Vault) │    │ Task Coordination  │  └───────────┘ │
│              └────────────────────┘    └─────────┬──────────┘                │
└──────────────────────────────────────────────────┼───────────────────────────┘
                                                   │ Secure Internal RPC / Queue
┌──────────────────────────────────────────────────▼───────────────────────────┐
│                  WINDOWS VPS CLUSTER (MT5 EXECUTION WORKERS)                 │
│                                                                              │
│  ┌────────────────────────────────┐   ┌────────────────────────────────┐     │
│  │ Worker Node 1 (Portable MT5)   │   │ Worker Node N (Portable MT5)   │     │
│  │ - Isolated terminal64.exe /acc │   │ - Isolated terminal64.exe /acc │     │
│  │ - Python MetaTrader5 IPC       │   │ - Python MetaTrader5 IPC       │     │
│  │ - Live quotes, margin, orders  │   │ - Live quotes, margin, orders  │     │
│  └───────────────┬────────────────┘   └───────────────┬────────────────┘     │
└──────────────────┼────────────────────────────────────┼──────────────────────┘
                   ▼                                    ▼
         Broker MT5 Servers                   Broker MT5 Servers
```

### Why Windows VPS for MT5?
MetaTrader 5's official Python API (`MetaTrader5`) communicates over Windows IPC with a running `terminal64.exe` process. Serverless containers (AWS Lambda, Vercel Functions) cannot host persistent Windows desktop/IPC terminals. Therefore:
- The **Web Frontend**, **FastAPI Control Plane**, **PostgreSQL**, **Redis**, and **AI/Backtest Engine** run 24/7 in cloud containers.
- **MT5 Execution Workers** run 24/7 on Windows VPS nodes, spawning isolated `/portable` MT5 terminal directories per connected account (`MT5_INSTANCES_DIR/<account_id>/terminal64.exe /portable`).

---

## 2. Multi-Tenant Database Schema (PostgreSQL)

Every user-owned table carries a `user_id` foreign key and is enforced at the service/query layer so no user can ever read or mutate another user's data.

1. **`users`**: `id` (UUID PK), `email` (unique), `full_name`, `password_hash` (PBKDF2-SHA256 / bcrypt), `role` (`user` | `admin`), `is_verified`, `is_active`, `is_suspended`, `verification_token`, `reset_token`, `reset_token_expires_at`, `created_at`, `updated_at`.
2. **`mt5_accounts`**: `id` (UUID PK), `user_id` (FK -> `users.id`), `label`, `login`, `server`, `encrypted_password` (AES-256 / Fernet with `key_version`), `key_version`, `connection_status` (`CONNECTED` | `DISCONNECTED` | `ERROR`), `account_mode` (`demo` | `live`), `currency`, `leverage`, `balance`, `equity`, `margin_used`, `margin_free`, `last_heartbeat_at`, `last_error`, `created_at`.
3. **`trading_permissions`**: `id` (UUID PK), `user_id` (unique FK), `mode` (`VIEW_ONLY` | `SIGNAL_MODE` | `APPROVAL_MODE` | `AUTO_TRADE` | `PAUSE_TRADING` | `DISCONNECTED`), `updated_at`.
4. **`risk_settings`**: `id` (UUID PK), `user_id` (unique FK), `risk_per_trade_pct` (0.5), `max_daily_loss_pct` (2.0), `max_drawdown_pct` (10.0), `max_open_trades` (3), `max_lot_size` (1.0), `max_correlated_exposure` (2), `max_spread_pips` (2.5), `allowed_sessions_json`, `allowed_instruments_json`, `emergency_stop` (bool), `updated_at`.
5. **`ai_signals`**: `id` (UUID PK), `user_id` (FK), `mt5_account_id` (FK), `symbol`, `asset_class` (`forex` | `metals` | `crypto`), `timeframe`, `direction` (`BUY` | `SELL` | `WAIT`), `entry_price`, `stop_loss`, `take_profit`, `rr_ratio`, `calibrated_probability`, `strategy`, `market_structure_json`, `indicators_json`, `rejection_reason`, `created_at`.
6. **`trade_proposals`**: `id` (UUID PK), `user_id` (FK), `mt5_account_id` (FK), `signal_id` (FK), `symbol`, `side`, `volume`, `entry_price`, `stop_loss`, `take_profit`, `rr_ratio`, `calibrated_probability`, `margin_required`, `estimated_risk_amount`, `status` (`PENDING` | `APPROVED` | `REJECTED` | `EXPIRED` | `EXECUTED` | `FAILED`), `rejection_reason`, `expires_at`, `created_at`, `updated_at`.
7. **`trades`**: `id` (UUID PK), `user_id` (FK), `mt5_account_id` (FK), `proposal_id` (nullable FK), `ticket`, `symbol`, `side`, `mode` (`paper` | `live`), `volume`, `entry_price`, `stop_loss`, `take_profit`, `exit_price`, `pnl`, `commission`, `swap`, `status` (`OPEN` | `CLOSED`), `opened_at`, `closed_at`.
8. **`backtest_runs`**: `id` (UUID PK), `user_id` (FK), `symbol`, `timeframe`, `bars_tested`, `initial_balance`, `leverage`, `total_trades`, `win_rate`, `profit_factor`, `max_drawdown_pct`, `sharpe_ratio`, `expected_value`, `monte_carlo_p95_dd`, `walk_forward_json`, `equity_curve_json`, `created_at`.
9. **`audit_logs`**: `id` (UUID PK), `user_id` (nullable FK), `actor_id` (nullable FK), `action`, `resource_type`, `resource_id`, `ip_address`, `details_json`, `created_at`.
10. **`system_metrics`**: `id` (UUID PK), `worker_id`, `cpu_pct`, `memory_pct`, `active_terminals`, `queue_depth`, `status`, `recorded_at`.

---

## 3. MT5 Connection & Leverage-Aligned Risk Architecture ($5+ Accounts)

1. **Encrypted Credential Vault**: MT5 passwords are encrypted at rest using versioned symmetric keys (`FERNET_KEYS` supporting seamless key rotation) and are **never** returned to the frontend or visible to admins.
2. **Broker Symbol Resolution**: Maps canonical symbols (`EURUSD`, `XAUUSD`, `BTCUSD`) to broker-specific names (`EURUSDm`, `EURUSD.raw`, `XAUUSD.a`, `BTCUSD.c`) by inspecting `mt5.symbols_get()`.
3. **Leverage-Aligned Margin & $5 Feasibility Check**:
   - Reads live `account.leverage` (e.g., `1:30`, `1:100`, `1:500`, `1:2000`), `account.margin_free`, `symbol.volume_min`, `symbol.volume_step`, `symbol.trade_contract_size`, `symbol.trade_tick_value`, `symbol.trade_tick_size`, and `symbol.trade_stops_level`.
   - Calculates exact margin required for `volume_min`:
     $$\text{Margin}_{\min} = \frac{\text{volume\_min} \times \text{contract\_size} \times \text{entry\_price}}{\text{leverage}}$$
     (or via `mt5.order_calc_margin()` when connected to live MT5).
   - Calculates exact cash risk at `volume_min`:
     $$\text{Risk}_{\min} = \frac{|\text{entry} - \text{SL}|}{\text{tick\_size}} \times \text{tick\_value} \times \text{volume\_min}$$
   - **Strict $5+ Feasibility Gate**:
     - Rejects if `Margin_min > free_margin * 0.80` (prevents immediate margin call/stop-out).
     - Rejects if `Risk_min > equity * (risk_per_trade_pct / 100)` (never forces an oversized trade on a $5 account).
     - Computes `max_lots_by_margin = floor((free_margin * 0.80) / margin_per_lot / volume_step) * volume_step`.
     - Computes `optimal_lots = min(lots_by_risk, max_lots_by_margin, user.max_lot_size, broker.volume_max)`.

---

## 4. 14-Stage Development Roadmap

1. Architecture & PostgreSQL/Alembic database schema.
2. Authentication (Register, Login, Email Verification, Password Reset, JWT, Rate Limiting).
3. Multi-tenant isolation & Encrypted MT5 Credential Vault with key rotation.
4. MT5 Worker Gateway (connect, disconnect, leverage/margin/positions/history/orders).
5. 6 Individual Trading Permissions (`VIEW_ONLY`, `SIGNAL_MODE`, `APPROVAL_MODE`, `AUTO_TRADE`, `PAUSE_TRADING`, `DISCONNECTED`).
6. Multi-Asset AI Engine (Forex, Metals, Crypto: SMC + Indicators + Fibonacci + XGBoost/RF calibrated probabilities).
7. Leverage-Aligned Risk Management ($5+ feasibility, daily loss, drawdown, spread, session & correlation guards).
8. Trade Execution Engine (approval queue, live revalidation, paper & live MT5 execution).
9. Real-time WebSocket & Redis event bus.
10. Individual User Dashboard (React + TypeScript + Tailwind CSS).
11. Separate Administrator Dashboard (users, engine health, audit logs, suspension — zero access to plaintext MT5 passwords or funds).
12. Backtesting, Walk-Forward Validation & Monte Carlo Simulation.
13. Security & Multi-Tenant Isolation Tests.
14. Docker Compose + Windows VPS Deployment & Documentation.
