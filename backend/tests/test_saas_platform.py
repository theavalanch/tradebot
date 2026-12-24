from __future__ import annotations

import math
import os
from datetime import datetime, timedelta, timezone

# Ensure tests always run against an isolated local SQLite DB, never production Neon Postgres
os.environ["DATABASE_URL"] = "sqlite:///./data/test_saas.db"

import pytest
from fastapi.testclient import TestClient

from app.core.database import Base, SessionLocal, engine
from app.core.security import decrypt_secret, encrypt_secret, hash_password
from app.engine.ai_engine import generate_multi_asset_signal
from app.engine.backtester import run_advanced_backtest
from app.engine.risk_engine import evaluate_leverage_and_risk
from app.main import app
from app.models.domain import MT5Account, RiskSetting, TradingPermission, User


@pytest.fixture(autouse=True)
def reset_db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield


def _synthetic_bars(count: int = 220, drift: float = 0.0003, base: float = 1.1000) -> list[dict]:
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    bars = []
    px = base
    for i in range(count):
        o = px
        c = px + drift + 0.0003 * math.sin(i / 4.0)
        bars.append(
            {
                "time": (start + timedelta(hours=i)).isoformat(),
                "open": round(o, 5),
                "high": round(max(o, c) + 0.0004, 5),
                "low": round(min(o, c) - 0.0004, 5),
                "close": round(c, 5),
                "tick_volume": 1000 + i * 5,
            }
        )
        px = c
    return bars


def _register_and_login(client: TestClient, email: str, password: str = "StrongPass123!") -> tuple[str, str]:
    reg = client.post("/api/auth/register", json={"email": email, "full_name": "Test Trader", "password": password})
    assert reg.status_code == 201
    v_tok = reg.json()["verification_token"]
    assert client.post("/api/auth/verify-email", json={"token": v_tok}).status_code == 200
    login = client.post("/api/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200
    return login.json()["access_token"], reg.json()["user_id"]


def test_encrypted_vault_roundtrip() -> None:
    secret = "MySecretMT5Pass!99"
    enc = encrypt_secret(secret)
    assert enc != secret
    assert decrypt_secret(enc) == secret


def test_leverage_aligned_5_dollar_feasibility() -> None:
    risk = RiskSetting(user_id="u1", risk_per_trade_pct=0.5, max_lot_size=1.0, max_spread_pips=3.0)
    spec = {"volume_min": 0.01, "volume_max": 10.0, "volume_step": 0.01, "contract_size": 100_000.0, "tick_size": 0.00001, "tick_value": 1.0}

    # $5 account at 1:30 leverage -> min lot 0.01 EURUSD requires ~$36.67 margin -> MUST reject
    acc_low_lev = MT5Account(id="a1", user_id="u1", login="1", server="s", encrypted_password="x", leverage=30, balance=5.0, equity=5.0, margin_free=5.0)
    res_low = evaluate_leverage_and_risk(acc_low_lev, risk, "EURUSD", "buy", 1.1000, 1.0990, 1.0, spec, [], 0.0)
    assert not res_low.allowed
    assert "margin" in (res_low.rejection_reason or "").lower()

    # $5 account at 1:500 leverage with 0.5% risk ($0.025) and 10 pip SL ($1.00 risk on 0.01 lot) -> MUST reject due to small-account risk protection
    acc_hi_lev = MT5Account(id="a2", user_id="u1", login="1", server="s", encrypted_password="x", leverage=500, balance=5.0, equity=5.0, margin_free=5.0)
    res_risk = evaluate_leverage_and_risk(acc_hi_lev, risk, "EURUSD", "buy", 1.1000, 1.0990, 1.0, spec, [], 0.0)
    assert not res_risk.allowed
    assert "small-account protection" in (res_risk.rejection_reason or "").lower()

    # $500 account at 1:500 leverage with 10 pip SL -> 0.5% risk = $2.50 -> 0.02 lots allowed
    acc_ok = MT5Account(id="a3", user_id="u1", login="1", server="s", encrypted_password="x", leverage=500, balance=500.0, equity=500.0, margin_free=500.0)
    res_ok = evaluate_leverage_and_risk(acc_ok, risk, "EURUSD", "buy", 1.1000, 1.0990, 1.0, spec, [], 0.0)
    assert res_ok.allowed
    assert res_ok.volume == 0.02


def test_multi_asset_ai_and_backtest() -> None:
    bars_fx = _synthetic_bars(220, drift=0.0003, base=1.10)
    sig = generate_multi_asset_signal("XAUUSD", {"H1": bars_fx, "H4": bars_fx}, primary_tf="H1")
    assert sig["asset_class"] == "metals"
    assert sig["direction"] in ("BUY", "SELL", "WAIT")
    assert 0.5 <= sig["calibrated_probability"] <= 0.95

    bt = run_advanced_backtest("EURUSD", "H1", bars_fx, initial_balance=1000.0, leverage=100)
    assert bt["bars_tested"] == 220
    assert "monte_carlo_p95_dd" in bt
    assert "walk_forward" in bt


def test_multi_tenant_isolation_and_admin_rbac() -> None:
    client = TestClient(app)
    tok_a, uid_a = _register_and_login(client, "alice@example.com")
    tok_b, _ = _register_and_login(client, "bob@example.com")

    # Alice registers local MT5 identity (legacy /api/mt5/connect is deprecated with 410)
    res_legacy = client.post(
        "/api/mt5/connect",
        headers={"Authorization": f"Bearer {tok_a}"},
        json={"label": "Alice Demo", "login": "123456", "server": "Demo-Server", "password": "PlaintextSecretPassword", "account_mode": "demo"},
    )
    assert res_legacy.status_code == 410

    res_conn = client.post(
        "/api/mt5/register-local",
        headers={"Authorization": f"Bearer {tok_a}"},
        json={"label": "Alice Demo", "login": "123456", "server": "Demo-Server", "account_mode": "demo"},
    )
    assert res_conn.status_code == 200
    assert "encrypted_password" not in str(res_conn.json())

    # Bob must NOT see Alice's MT5 account
    bob_acc = client.get("/api/mt5/account", headers={"Authorization": f"Bearer {tok_b}"})
    assert bob_acc.status_code == 200
    assert bob_acc.json()["account"] is None

    # Non-admin blocked from admin endpoints
    assert client.get("/api/admin/users", headers={"Authorization": f"Bearer {tok_a}"}).status_code == 403

    # Create admin and verify admin cannot see plaintext password
    db = SessionLocal()
    try:
        adm = User(email="admin@acebot.ai", full_name="Admin", password_hash=hash_password("AdminPass123!"), role="admin", is_verified=True)
        db.add(adm)
        db.flush()
        db.add(TradingPermission(user_id=adm.id, mode="VIEW_ONLY"))
        db.add(RiskSetting(user_id=adm.id))
        db.commit()
    finally:
        db.close()

    adm_tok = client.post("/api/auth/login", json={"email": "admin@acebot.ai", "password": "AdminPass123!"}).json()["access_token"]
    users_res = client.get("/api/admin/users", headers={"Authorization": f"Bearer {adm_tok}"})
    assert users_res.status_code == 200
    assert "PlaintextSecretPassword" not in users_res.text
    assert client.post(f"/api/admin/users/{uid_a}/suspend", headers={"Authorization": f"Bearer {adm_tok}"}).status_code == 200
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {tok_a}"}).status_code == 403
