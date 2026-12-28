from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone

os.environ["DATABASE_URL"] = "sqlite:///./data/test_saas.db"

import pytest
from fastapi.testclient import TestClient

from app.core.database import Base, SessionLocal, engine
from app.engine.risk_engine import evaluate_leverage_and_risk, is_within_trading_hours
from app.main import app
from app.models.domain import (
    AccountTradingAuthorization,
    ConnectorDevice,
    ExecutionCommand,
    MT5Account,
    RiskSetting,
    Trade,
    TradeProposal,
)


@pytest.fixture(autouse=True)
def reset_db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield


def _register_and_login(client: TestClient, email: str, password: str = "StrongPass123!") -> tuple[str, str]:
    reg = client.post("/api/auth/register", json={"email": email, "full_name": "Tester", "password": password})
    assert reg.status_code == 201
    v_tok = reg.json()["verification_token"]
    assert client.post("/api/auth/verify-email", json={"token": v_tok}).status_code == 200
    login = client.post("/api/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200
    return login.json()["access_token"], reg.json()["user_id"]


def _setup_local_demo_account(client: TestClient, tok: str, account_mode: str = "demo") -> tuple[str, str]:
    reg = client.post(
        "/api/mt5/register-local",
        headers={"Authorization": f"Bearer {tok}"},
        json={"label": "Test MT5", "login": "990011", "server": "Exness-MT5Trial", "account_mode": account_mode},
    )
    assert reg.status_code == 200
    account_id = reg.json()["account"]["id"]
    conn = client.post(
        "/api/connector/register",
        headers={"Authorization": f"Bearer {tok}"},
        json={"mt5_account_id": account_id, "name": "Test Connector"},
    )
    assert conn.status_code == 200
    return account_id, conn.json()["connector_token"]


def _send_heartbeat(client: TestClient, connector_token: str, account_mode: str = "demo", balance: float = 1000.0):
    bars = []
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    px = 1.1000
    for i in range(120):
        c = px + 0.0002
        bars.append({
            "time": (start + timedelta(hours=i)).isoformat(),
            "open": round(px, 5),
            "high": round(c + 0.0003, 5),
            "low": round(px - 0.0003, 5),
            "close": round(c, 5),
            "tick_volume": 500,
        })
        px = c
    res = client.post(
        "/api/connector/heartbeat",
        headers={"Authorization": f"Bearer {connector_token}"},
        json={
            "terminal_connected": True,
            "account_login": "990011",
            "broker_server": "Exness-MT5Trial",
            "balance": balance,
            "equity": balance,
            "margin_free": balance,
            "margin_used": 0.0,
            "leverage": 500,
            "currency": "USD",
            "account_mode": account_mode,
            "open_positions": [{"ticket": 1001, "symbol": "EURUSD", "side": "buy", "volume": 0.01, "price_open": 1.1000, "price_current": 1.1020, "sl": 1.0980, "tp": 1.1050, "profit": 2.0}],
            "historical_deals": [{"ticket": 888, "order": 777, "symbol": "EURUSD", "volume": 0.01, "price": 1.0990, "profit": 5.5}],
            "market_data": {
                "EURUSD": {
                    "tick": {"bid": 1.1020, "ask": 1.1021, "spread_pips": 1.0},
                    "spec": {"volume_min": 0.01, "volume_max": 10.0, "volume_step": 0.01, "contract_size": 100000.0, "tick_size": 0.00001, "tick_value": 1.0},
                    "bars": {"H1": bars, "H4": bars},
                }
            },
        },
    )
    assert res.status_code == 200
    return res.json()


def test_account_ownership_and_isolation() -> None:
    client = TestClient(app)
    tok_a, _ = _register_and_login(client, "owner_a@example.com")
    tok_b, _ = _register_and_login(client, "other_b@example.com")
    acc_a, _ = _setup_local_demo_account(client, tok_a)

    # B cannot read, modify, or revoke A's authorization
    assert client.get(f"/api/connector/accounts/{acc_a}/authorization", headers={"Authorization": f"Bearer {tok_b}"}).status_code == 404
    assert client.put(
        f"/api/connector/accounts/{acc_a}/authorization",
        headers={"Authorization": f"Bearer {tok_b}"},
        json={"mode": "MANUAL", "confirm": True},
    ).status_code == 404
    assert client.post(f"/api/connector/accounts/{acc_a}/revoke", headers={"Authorization": f"Bearer {tok_b}"}).status_code == 404


def test_authorization_defaults_reload_and_manual_to_auto_phrase() -> None:
    client = TestClient(app)
    tok, _ = _register_and_login(client, "auth_flow@example.com")
    acc_id, _ = _setup_local_demo_account(client, tok)

    # Must default to ANALYSIS_ONLY on connect
    initial = client.get(f"/api/connector/accounts/{acc_id}/authorization", headers={"Authorization": f"Bearer {tok}"})
    assert initial.status_code == 200
    assert initial.json()["mode"] == "ANALYSIS_ONLY"
    assert initial.json()["authorized"] is False

    # Enable MANUAL
    man = client.put(
        f"/api/connector/accounts/{acc_id}/authorization",
        headers={"Authorization": f"Bearer {tok}"},
        json={"mode": "MANUAL", "confirm": True, "max_lot_size": 0.05, "risk_per_trade_pct": 0.5, "max_daily_loss_pct": 2.0, "max_open_positions": 2, "allowed_instruments": ["EURUSD"]},
    )
    assert man.status_code == 200
    assert man.json()["mode"] == "MANUAL"

    # Switching MANUAL -> AUTOMATIC without confirm_phrase MUST fail
    bad_auto = client.put(
        f"/api/connector/accounts/{acc_id}/authorization",
        headers={"Authorization": f"Bearer {tok}"},
        json={"mode": "AUTOMATIC", "confirm": True, "max_lot_size": 0.05, "risk_per_trade_pct": 0.5, "max_daily_loss_pct": 2.0, "max_open_positions": 2, "allowed_instruments": ["EURUSD"]},
    )
    assert bad_auto.status_code == 400

    # With exact confirm_phrase it succeeds and persists on reload
    ok_auto = client.put(
        f"/api/connector/accounts/{acc_id}/authorization",
        headers={"Authorization": f"Bearer {tok}"},
        json={"mode": "AUTOMATIC", "confirm": True, "confirm_phrase": "ENABLE AUTOMATIC", "max_lot_size": 0.05, "risk_per_trade_pct": 0.5, "max_daily_loss_pct": 2.0, "max_open_positions": 2, "allowed_instruments": ["EURUSD"]},
    )
    assert ok_auto.status_code == 200
    reloaded = client.get(f"/api/connector/accounts/{acc_id}/authorization", headers={"Authorization": f"Bearer {tok}"})
    assert reloaded.json()["mode"] == "AUTOMATIC"


def test_live_account_blocked_from_execution_but_allows_readonly_analysis() -> None:
    client = TestClient(app)
    tok, _ = _register_and_login(client, "live_ro@example.com")
    acc_id, c_tok = _setup_local_demo_account(client, tok, account_mode="live")
    _send_heartbeat(client, c_tok, account_mode="live", balance=2500.0)

    # Cannot authorize MANUAL or AUTOMATIC on live account
    res = client.put(
        f"/api/connector/accounts/{acc_id}/authorization",
        headers={"Authorization": f"Bearer {tok}"},
        json={"mode": "MANUAL", "confirm": True},
    )
    assert res.status_code == 403

    # Read-only live analysis works using ConnectorTelemetry
    ana = client.post("/api/ai/analyze", headers={"Authorization": f"Bearer {tok}"}, json={"symbol": "EURUSD", "timeframe": "H1"})
    assert ana.status_code == 200
    assert ana.json()["symbol"] == "EURUSD"
    # Live positions & historical deals readable
    pos = client.get("/api/mt5/positions", headers={"Authorization": f"Bearer {tok}"})
    assert pos.status_code == 200
    assert len(pos.json()["open_positions"]) == 1
    assert len(pos.json()["historical_deals"]) == 1

    # No execution commands were queued
    cmds = client.get("/api/connector/commands", headers={"Authorization": f"Bearer {tok}"}).json()["commands"]
    assert len(cmds) == 0


def test_risk_limits_trading_hours_and_emergency_stop() -> None:
    risk = RiskSetting(
        user_id="u1",
        risk_per_trade_pct=1.0,
        max_lot_size=0.05,
        max_open_trades=1,
        max_daily_loss_pct=2.0,
        max_spread_pips=3.0,
        trading_hours_start=8,
        trading_hours_end=16,
        emergency_stop=False,
    )
    auth = AccountTradingAuthorization(
        user_id="u1",
        mt5_account_id="a1",
        mode="MANUAL",
        max_lot_size=0.02,
        risk_per_trade_pct=0.5,
        max_daily_loss_pct=2.0,
        max_open_positions=1,
        allowed_instruments_json=json.dumps(["EURUSD"]),
    )
    acc = MT5Account(id="a1", user_id="u1", login="1", server="s", encrypted_password="x", leverage=500, balance=1000.0, equity=1000.0, margin_free=1000.0)
    spec = {"volume_min": 0.01, "volume_max": 10.0, "volume_step": 0.01, "contract_size": 100000.0, "tick_size": 0.00001, "tick_value": 1.0}

    assert is_within_trading_hours(8, 16, datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc))
    assert not is_within_trading_hours(8, 16, datetime(2026, 1, 1, 20, 0, tzinfo=timezone.utc))

    # Outside trading hours -> rejected
    out_hrs = evaluate_leverage_and_risk(acc, risk, "EURUSD", "buy", 1.10, 1.0990, 1.0, spec, [], 0.0, account_auth=auth, now=datetime(2026, 1, 1, 20, 0, tzinfo=timezone.utc))
    assert not out_hrs.allowed
    assert "trading hours" in (out_hrs.rejection_reason or "").lower()

    # Disallowed instrument -> rejected
    bad_sym = evaluate_leverage_and_risk(acc, risk, "GBPUSD", "buy", 1.25, 1.2490, 1.0, spec, [], 0.0, account_auth=auth, now=datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc))
    assert not bad_sym.allowed

    # Emergency stop -> rejected
    risk.emergency_stop = True
    estop = evaluate_leverage_and_risk(acc, risk, "EURUSD", "buy", 1.10, 1.0990, 1.0, spec, [], 0.0, account_auth=auth, now=datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc))
    assert not estop.allowed
    assert "emergency" in (estop.rejection_reason or "").lower()


def test_command_expiry_duplicate_report_partial_fill_reconciliation_and_revoke() -> None:
    client = TestClient(app)
    tok, uid = _register_and_login(client, "lifecycle@example.com")
    acc_id, c_tok = _setup_local_demo_account(client, tok)
    _send_heartbeat(client, c_tok, account_mode="demo", balance=1000.0)

    # Authorize MANUAL
    assert client.put(
        f"/api/connector/accounts/{acc_id}/authorization",
        headers={"Authorization": f"Bearer {tok}"},
        json={"mode": "MANUAL", "confirm": True, "max_lot_size": 0.1, "risk_per_trade_pct": 1.0, "max_daily_loss_pct": 5.0, "max_open_positions": 5, "allowed_instruments": ["EURUSD"]},
    ).status_code == 200

    # Insert an expired command and a valid MANUAL command directly to test pull_commands + reporting
    db = SessionLocal()
    try:
        prop_val = TradeProposal(
            user_id=uid,
            mt5_account_id=acc_id,
            symbol="EURUSD",
            side="buy",
            volume=0.05,
            entry_price=1.102,
            stop_loss=1.099,
            take_profit=1.108,
            rr_ratio=2.0,
            calibrated_probability=0.75,
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
            status="QUEUED",
        )
        pending_prop = TradeProposal(
            user_id=uid,
            mt5_account_id=acc_id,
            symbol="EURUSD",
            side="buy",
            volume=0.01,
            entry_price=1.102,
            stop_loss=1.099,
            take_profit=1.108,
            rr_ratio=2.0,
            calibrated_probability=0.72,
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
            status="PENDING",
        )
        db.add_all([prop_val, pending_prop])
        db.flush()

        expired_cmd = ExecutionCommand(
            user_id=uid,
            mt5_account_id=acc_id,
            command_type="PLACE_APPROVED_ORDER",
            payload_json=json.dumps({"mode": "mt5", "symbol": "EURUSD", "side": "buy", "volume": 0.01}),
            status="PENDING",
            expires_at=datetime.now(timezone.utc) - timedelta(seconds=10),
        )
        valid_cmd = ExecutionCommand(
            user_id=uid,
            mt5_account_id=acc_id,
            command_type="PLACE_APPROVED_ORDER",
            payload_json=json.dumps({"mode": "mt5", "proposal_id": prop_val.id, "symbol": "EURUSD", "side": "buy", "volume": 0.05, "entry_price": 1.102, "stop_loss": 1.099, "take_profit": 1.108}),
            status="PENDING",
            expires_at=datetime.now(timezone.utc) + timedelta(seconds=120),
        )
        uncertain_cmd = ExecutionCommand(
            user_id=uid,
            mt5_account_id=acc_id,
            command_type="PLACE_APPROVED_ORDER",
            payload_json=json.dumps({"mode": "mt5", "symbol": "EURUSD", "side": "sell", "volume": 0.02, "entry_price": 1.102, "stop_loss": 1.105, "take_profit": 1.096}),
            status="PENDING",
            expires_at=datetime.now(timezone.utc) + timedelta(seconds=120),
        )
        db.add_all([expired_cmd, valid_cmd, uncertain_cmd])
        db.commit()
        exp_id, val_id, unc_id = expired_cmd.id, valid_cmd.id, uncertain_cmd.id
    finally:
        db.close()

    # Pull commands -> expired_cmd marked EXPIRED; valid_cmd returned as CLAIMED (1 command claimed per pull)
    pulled = client.post("/api/connector/commands/pull", headers={"Authorization": f"Bearer {c_tok}"})
    assert pulled.status_code == 200
    pulled_ids = [c["command_id"] for c in pulled.json()["commands"]]
    assert exp_id not in pulled_ids
    assert val_id in pulled_ids

    # Partial fill report + duplicate report idempotency
    rep1 = client.post(
        "/api/connector/executions/report",
        headers={"Authorization": f"Bearer {c_tok}"},
        json={
            "command_id": val_id,
            "outcome": "PARTIALLY_FILLED",
            "broker_ticket": 55501,
            "message": "Partial fill",
            "broker_result": {"filled_volume": 0.03, "price": 1.1021},
        },
    )
    assert rep1.status_code == 200
    rep_dup = client.post(
        "/api/connector/executions/report",
        headers={"Authorization": f"Bearer {c_tok}"},
        json={
            "command_id": val_id,
            "outcome": "PARTIALLY_FILLED",
            "broker_ticket": 55501,
            "message": "Duplicate",
            "broker_result": {"filled_volume": 0.03, "price": 1.1021},
        },
    )
    assert rep_dup.status_code == 200
    assert rep_dup.json()["duplicate_report"] is True

    # Verify only 1 Trade created with actual filled_volume 0.03
    trades = client.get("/api/trades", headers={"Authorization": f"Bearer {tok}"}).json()["trades"]
    assert len(trades) == 1
    assert trades[0]["volume"] == 0.03

    # Pull next command -> uncertain_cmd, simulate abandoned claim lease (>60s) -> RECONCILIATION_REQUIRED
    pulled_unc = client.post("/api/connector/commands/pull", headers={"Authorization": f"Bearer {c_tok}"})
    assert pulled_unc.status_code == 200
    assert unc_id in [c["command_id"] for c in pulled_unc.json()["commands"]]

    db = SessionLocal()
    try:
        cmd_obj = db.query(ExecutionCommand).filter(ExecutionCommand.id == unc_id).first()
        assert cmd_obj is not None
        cmd_obj.claimed_at = datetime.now(timezone.utc) - timedelta(seconds=90)
        db.commit()
    finally:
        db.close()

    pulled2 = client.post("/api/connector/commands/pull", headers={"Authorization": f"Bearer {c_tok}"}).json()
    assert any(c["command_id"] == unc_id for c in pulled2["reconcile_commands"])

    rec = client.post(
        "/api/connector/reconcile",
        headers={"Authorization": f"Bearer {c_tok}"},
        json={
            "command_id": unc_id,
            "found": True,
            "broker_ticket": 55502,
            "filled_volume": 0.02,
            "price": 1.1019,
            "message": "Found in deal history",
        },
    )
    assert rec.status_code == 200
    assert rec.json()["status"] == "EXECUTED"

    # Position management commands queue properly
    assert client.post("/api/mt5/positions/1001/breakeven", headers={"Authorization": f"Bearer {tok}"}).status_code == 200
    assert client.post("/api/mt5/positions/1001/modify", headers={"Authorization": f"Bearer {tok}"}, json={"stop_loss": 1.1005, "take_profit": 1.1060}).status_code == 200
    assert client.post("/api/mt5/positions/1001/close", headers={"Authorization": f"Bearer {tok}"}).status_code == 200

    # Revoke authorization -> cancels pending commands & pending proposals immediately
    rev = client.post(f"/api/connector/accounts/{acc_id}/revoke", headers={"Authorization": f"Bearer {tok}"})
    assert rev.status_code == 200
    assert rev.json()["mode"] == "ANALYSIS_ONLY"
    cmds_after = client.get("/api/connector/commands", headers={"Authorization": f"Bearer {tok}"}).json()["commands"]
    assert all(c["status"] != "PENDING" for c in cmds_after)
    props_after = client.get("/api/proposals", headers={"Authorization": f"Bearer {tok}"}).json()["proposals"]
    assert all(p["status"] != "PENDING" for p in props_after)


def test_connector_stale_heartbeat_marks_offline() -> None:
    client = TestClient(app)
    tok, _ = _register_and_login(client, "stale_conn@example.com")
    acc_id, c_tok = _setup_local_demo_account(client, tok)
    _send_heartbeat(client, c_tok)
    assert client.get("/api/connector/status", headers={"Authorization": f"Bearer {tok}"}).json()["connected"] is True

    db = SessionLocal()
    try:
        dev = db.query(ConnectorDevice).filter(ConnectorDevice.mt5_account_id == acc_id).first()
        assert dev is not None
        dev.last_heartbeat_at = datetime.now(timezone.utc) - timedelta(seconds=120)
        db.commit()
    finally:
        db.close()

    st = client.get("/api/connector/status", headers={"Authorization": f"Bearer {tok}"}).json()
    assert st["connected"] is False
    assert st["status"] == "OFFLINE"


def test_connector_verify_and_deep_scan_all_pairs_auto_and_live() -> None:
    client = TestClient(app)
    # 1) Demo account with AUTOMATIC authorization -> deep scan queues PLACE_AUTO_ORDER
    tok_d, _ = _register_and_login(client, "autoscan_demo@example.com")
    acc_d, c_tok_d = _setup_local_demo_account(client, tok_d, account_mode="demo")
    ver = client.get("/api/connector/verify", headers={"Authorization": f"Bearer {c_tok_d}"})
    assert ver.status_code == 200
    assert ver.json()["authenticated"] is True
    assert ver.json()["login"] == "990011"

    _send_heartbeat(client, c_tok_d, account_mode="demo", balance=1000.0)
    assert client.put(
        f"/api/connector/accounts/{acc_d}/authorization",
        headers={"Authorization": f"Bearer {tok_d}"},
        json={"mode": "AUTOMATIC", "confirm": True, "max_lot_size": 0.1, "risk_per_trade_pct": 1.0, "max_daily_loss_pct": 5.0, "max_open_positions": 3, "allowed_instruments": ["EURUSD"]},
    ).status_code == 200

    scan_demo = client.post("/api/ai/scan-all", headers={"Authorization": f"Bearer {tok_d}"}, json={"timeframe": "H1"})
    assert scan_demo.status_code == 200
    body_d = scan_demo.json()
    assert body_d["scanned"] == 1
    assert body_d["results"][0]["symbol"] == "EURUSD"
    assert body_d["results"][0]["adx_14"] is not None

    # 2) Live account -> connector authenticates & scans in LIVE_READ_ONLY without queueing orders
    tok_l, _ = _register_and_login(client, "autoscan_live@example.com")
    _, c_tok_l = _setup_local_demo_account(client, tok_l, account_mode="live")
    ver_l = client.get("/api/connector/verify", headers={"Authorization": f"Bearer {c_tok_l}"})
    assert ver_l.status_code == 200
    assert ver_l.json()["account_mode"] == "live"
    _send_heartbeat(client, c_tok_l, account_mode="live", balance=2000.0)

    scan_live = client.post("/api/ai/scan-all", headers={"Authorization": f"Bearer {tok_l}"}, json={"timeframe": "H1"})
    assert scan_live.status_code == 200
    assert scan_live.json()["account_mode"] == "live"
    assert scan_live.json()["results"][0]["outcome"] in ("LIVE_READ_ONLY", "SIGNAL_WAIT")
    assert len(client.get("/api/connector/commands", headers={"Authorization": f"Bearer {tok_l}"}).json()["commands"]) == 0
