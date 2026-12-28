from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import enforce_rate_limit, get_verified_user
from app.core.config import settings
from app.core.database import get_db
from app.core.security import decrypt_secret
from app.engine.ai_engine import ALL_SUPPORTED_INSTRUMENTS, deep_scan_all_pairs, generate_multi_asset_signal
from app.engine.backtester import run_advanced_backtest
from app.engine.risk_engine import evaluate_leverage_and_risk
from app.models.domain import (
    AccountTradingAuthorization,
    AISignal,
    BacktestRun,
    ConnectorDevice,
    ConnectorTelemetry,
    MT5Account,
    RiskSetting,
    Trade,
    TradeProposal,
    TradingPermission,
    User,
)
from app.services.audit import record_audit
from app.services.mt5_worker import MT5WorkerClient, MT5WorkerUnavailable
from app.services.redis_bus import realtime_bus
from app.services.execution_queue import enqueue_execution_command

router = APIRouter(prefix="/api", tags=["trading"], dependencies=[Depends(enforce_rate_limit)])

PERMISSION_MODES = ("VIEW_ONLY", "SIGNAL_MODE", "APPROVAL_MODE", "AUTO_TRADE", "PAUSE_TRADING", "DISCONNECTED")


class UpdatePermissionRequest(BaseModel):
    mode: Literal["VIEW_ONLY", "SIGNAL_MODE", "APPROVAL_MODE", "AUTO_TRADE", "PAUSE_TRADING", "DISCONNECTED"]


class UpdateRiskRequest(BaseModel):
    risk_per_trade_pct: float = Field(gt=0.05, le=5.0)
    max_daily_loss_pct: float = Field(gt=0.1, le=20.0)
    max_drawdown_pct: float = Field(gt=1.0, le=50.0)
    max_open_trades: int = Field(ge=1, le=20)
    max_lot_size: float = Field(gt=0.0, le=50.0)
    max_correlated_exposure: int = Field(ge=1, le=10)
    max_spread_pips: float = Field(gt=0.0, le=50.0)
    allowed_sessions: list[str]
    allowed_instruments: list[str]
    trading_hours_start: int = Field(default=0, ge=0, le=23)
    trading_hours_end: int = Field(default=23, ge=0, le=23)
    emergency_stop: bool


class AnalyzeRequest(BaseModel):
    symbol: str = Field(default="EURUSD", max_length=24)
    timeframe: str = Field(default="H1", pattern="^(M5|M15|M30|H1|H4|D1)$")


class BacktestRequest(BaseModel):
    symbol: str = Field(default="EURUSD", max_length=24)
    timeframe: str = Field(default="H1", pattern="^(M5|M15|M30|H1|H4|D1)$")
    bars_count: int = Field(default=400, ge=150, le=3000)
    initial_balance: float = Field(default=1000.0, ge=5.0)
    leverage: int = Field(default=100, ge=1, le=3000)
    risk_per_trade_pct: float = Field(default=0.5, gt=0.05, le=5.0)
    spread_pips: float = Field(default=1.2, ge=0.0, le=20.0)


class ApproveProposalRequest(BaseModel):
    mode: Literal["paper", "live", "mt5"] = "paper"


class ExecuteSignalRequest(BaseModel):
    side: Literal["buy", "sell"] | None = None
    mode: Literal["paper", "mt5", "live"] = "mt5"
    volume: float | None = Field(default=None, gt=0)


@router.get("/instruments")
def list_instruments() -> dict:
    return {"instruments": list(ALL_SUPPORTED_INSTRUMENTS)}


@router.get("/permissions")
def get_permissions(user: User = Depends(get_verified_user), db: Session = Depends(get_db)) -> dict:
    perm = db.query(TradingPermission).filter(TradingPermission.user_id == user.id).first()
    if not perm:
        perm = TradingPermission(user_id=user.id, mode="APPROVAL_MODE")
        db.add(perm)
        db.commit()
        db.refresh(perm)
    return {"mode": perm.mode, "available_modes": list(PERMISSION_MODES), "updated_at": perm.updated_at.isoformat()}


@router.put("/permissions")
def update_permissions(
    req: UpdatePermissionRequest,
    request: Request,
    user: User = Depends(get_verified_user),
    db: Session = Depends(get_db),
) -> dict:
    perm = db.query(TradingPermission).filter(TradingPermission.user_id == user.id).first()
    if not perm:
        perm = TradingPermission(user_id=user.id, mode=req.mode)
        db.add(perm)
    else:
        perm.mode = req.mode
    if req.mode == "DISCONNECTED":
        acc = db.query(MT5Account).filter(MT5Account.user_id == user.id).first()
        if acc:
            acc.connection_status = "DISCONNECTED"
    db.commit()
    record_audit(db, "PERMISSION_UPDATED", "trading_permission", user_id=user.id, ip_address=request.client.host if request.client else None, details={"mode": req.mode})
    realtime_bus.publish_sync(user.id, "permission_changed", {"mode": req.mode})
    return {"mode": perm.mode}


@router.get("/risk")
def get_risk(user: User = Depends(get_verified_user), db: Session = Depends(get_db)) -> dict:
    r = db.query(RiskSetting).filter(RiskSetting.user_id == user.id).first()
    if not r:
        r = RiskSetting(user_id=user.id)
        db.add(r)
        db.commit()
        db.refresh(r)
    return {
        "risk_per_trade_pct": r.risk_per_trade_pct,
        "max_daily_loss_pct": r.max_daily_loss_pct,
        "max_drawdown_pct": r.max_drawdown_pct,
        "max_open_trades": r.max_open_trades,
        "max_lot_size": r.max_lot_size,
        "max_correlated_exposure": r.max_correlated_exposure,
        "max_spread_pips": r.max_spread_pips,
        "allowed_sessions": json.loads(r.allowed_sessions_json),
        "allowed_instruments": json.loads(r.allowed_instruments_json),
        "trading_hours_start": getattr(r, "trading_hours_start", 0),
        "trading_hours_end": getattr(r, "trading_hours_end", 23),
        "emergency_stop": r.emergency_stop,
    }


@router.put("/risk")
def update_risk(
    req: UpdateRiskRequest,
    user: User = Depends(get_verified_user),
    db: Session = Depends(get_db),
) -> dict:
    r = db.query(RiskSetting).filter(RiskSetting.user_id == user.id).first()
    if not r:
        r = RiskSetting(user_id=user.id)
        db.add(r)
    r.risk_per_trade_pct = req.risk_per_trade_pct
    r.max_daily_loss_pct = req.max_daily_loss_pct
    r.max_drawdown_pct = req.max_drawdown_pct
    r.max_open_trades = req.max_open_trades
    r.max_lot_size = req.max_lot_size
    r.max_correlated_exposure = req.max_correlated_exposure
    r.max_spread_pips = req.max_spread_pips
    r.allowed_sessions_json = json.dumps(req.allowed_sessions)
    r.allowed_instruments_json = json.dumps([s.upper() for s in req.allowed_instruments])
    r.trading_hours_start = req.trading_hours_start
    r.trading_hours_end = req.trading_hours_end
    r.emergency_stop = req.emergency_stop
    db.commit()
    record_audit(db, "RISK_UPDATED", "risk_settings", user_id=user.id, details={"emergency_stop": req.emergency_stop})
    return get_risk(user=user, db=db)


class ScanAllRequest(BaseModel):
    timeframe: Literal["M5", "M15", "M30", "H1", "H4", "D1"] = "H1"


@router.post("/ai/scan-all")
def scan_all_pairs(
    req: ScanAllRequest,
    user: User = Depends(get_verified_user),
    db: Session = Depends(get_db),
) -> dict:
    perm = db.query(TradingPermission).filter(TradingPermission.user_id == user.id).first()
    mode = perm.mode if perm else "APPROVAL_MODE"
    if mode == "DISCONNECTED":
        raise HTTPException(status_code=403, detail="Account is DISCONNECTED. Reconnect and update permissions first.")

    acc = db.query(MT5Account).filter(MT5Account.user_id == user.id).first()
    if not acc or acc.connection_status != "CONNECTED":
        raise HTTPException(status_code=400, detail="Connect your MT5 account to run deep multi-pair analysis.")

    auth = db.query(AccountTradingAuthorization).filter(
        AccountTradingAuthorization.mt5_account_id == acc.id,
        AccountTradingAuthorization.user_id == user.id,
    ).first()
    auth_mode = auth.mode if (auth and auth.revoked_at is None) else "ANALYSIS_ONLY"
    risk = db.query(RiskSetting).filter(RiskSetting.user_id == user.id).first() or RiskSetting(user_id=user.id)

    tel = db.query(ConnectorTelemetry).filter(
        ConnectorTelemetry.mt5_account_id == acc.id,
        ConnectorTelemetry.user_id == user.id,
    ).first()
    market_data = json.loads(tel.market_data_json) if tel else {}
    if not market_data:
        raise HTTPException(status_code=503, detail="Waiting for multi-pair market data from your Windows MT5 connector heartbeat.")

    open_trades = db.query(Trade).filter(Trade.user_id == user.id, Trade.status == "OPEN").all()
    today_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    today_closed = db.query(Trade).filter(Trade.user_id == user.id, Trade.status == "CLOSED", Trade.closed_at >= today_start).all()
    daily_pnl = sum(t.pnl for t in today_closed)

    ranked = deep_scan_all_pairs(market_data, primary_tf=req.timeframe)
    out_results: list[dict] = []
    for sig_data in ranked:
        spec = dict(sig_data.pop("spec", {}) or {})
        spec.setdefault("symbol", sig_data["symbol"])
        spec.setdefault("spread_pips", sig_data["spread_pips"])
        spec.setdefault("volume_min", 0.01)
        spec.setdefault("volume_max", 10.0)
        spec.setdefault("volume_step", 0.01)
        spec.setdefault("contract_size", 100_000.0)
        spec.setdefault("tick_size", 0.00001)
        spec.setdefault("tick_value", 1.0)

        eval_side = (sig_data["direction"] if sig_data["direction"] in ("BUY", "SELL") else sig_data.get("suggested_side", "BUY")).lower()
        feasibility = evaluate_leverage_and_risk(
            account=acc,
            risk=risk,
            symbol=sig_data["symbol"],
            side=eval_side,
            entry_price=sig_data["entry_price"],
            stop_loss=sig_data["stop_loss"],
            spread_pips=spec["spread_pips"],
            symbol_spec=spec,
            open_trades=open_trades,
            daily_realized_pnl=daily_pnl,
            account_auth=auth,
        )
        outcome = "SIGNAL_WAIT"
        if sig_data["direction"] in ("BUY", "SELL"):
            if not feasibility.allowed:
                outcome = f"REJECTED: {feasibility.rejection_reason}"
            elif acc.account_mode != "demo":
                outcome = "LIVE_READ_ONLY"
            elif auth_mode == "AUTOMATIC" and mode not in ("VIEW_ONLY", "PAUSE_TRADING"):
                prop = TradeProposal(
                    user_id=user.id,
                    mt5_account_id=acc.id,
                    symbol=sig_data["symbol"],
                    side=sig_data["direction"].lower(),
                    volume=feasibility.volume,
                    entry_price=sig_data["entry_price"],
                    stop_loss=sig_data["stop_loss"],
                    take_profit=sig_data["take_profit"],
                    rr_ratio=sig_data["rr_ratio"] or 2.0,
                    calibrated_probability=sig_data["calibrated_probability"],
                    margin_required=feasibility.margin_required,
                    estimated_risk_amount=feasibility.estimated_risk_amount,
                    expires_at=datetime.now(timezone.utc) + timedelta(seconds=60),
                    status="QUEUED",
                )
                db.add(prop)
                db.flush()
                try:
                    enqueue_execution_command(
                        db,
                        user_id=user.id,
                        mt5_account_id=acc.id,
                        command_type="PLACE_AUTO_ORDER",
                        payload={
                            "proposal_id": prop.id,
                            "symbol": prop.symbol,
                            "side": prop.side,
                            "volume": float(prop.volume),
                            "stop_loss": float(prop.stop_loss),
                            "take_profit": float(prop.take_profit),
                            "mode": "mt5",
                        },
                        ttl_seconds=60,
                    )
                    outcome = f"QUEUED_AUTO ({prop.volume} lots)"
                except ValueError as exc:
                    prop.status = "REJECTED"
                    prop.rejection_reason = str(exc)
                    outcome = f"BLOCKED: {exc}"
            elif auth_mode == "MANUAL":
                outcome = "ELIGIBLE_MANUAL"
            else:
                outcome = "ANALYSIS_ONLY"

        out_results.append(
            {
                "symbol": sig_data["symbol"],
                "timeframe": sig_data["timeframe"],
                "direction": sig_data["direction"],
                "calibrated_probability": sig_data["calibrated_probability"],
                "entry_price": sig_data["entry_price"],
                "stop_loss": sig_data["stop_loss"],
                "take_profit": sig_data["take_profit"],
                "adx_14": sig_data["indicators"].get("adx_14"),
                "rsi_14": sig_data["indicators"].get("rsi_14"),
                "advice": sig_data["advice"],
                "outcome": outcome,
            }
        )
    db.commit()
    return {
        "scanned": len(out_results),
        "account_mode": acc.account_mode,
        "authorization_mode": auth_mode,
        "results": out_results,
    }


@router.post("/ai/analyze")
def analyze_market(
    req: AnalyzeRequest,
    user: User = Depends(get_verified_user),
    db: Session = Depends(get_db),
) -> dict:
    perm = db.query(TradingPermission).filter(TradingPermission.user_id == user.id).first()
    mode = perm.mode if perm else "APPROVAL_MODE"
    if mode == "DISCONNECTED":
        raise HTTPException(status_code=403, detail="Account is DISCONNECTED. Reconnect and update permissions first.")

    acc = db.query(MT5Account).filter(MT5Account.user_id == user.id).first()
    if not acc or acc.connection_status != "CONNECTED":
        raise HTTPException(status_code=400, detail="Connect your MT5 account to analyze live broker rates.")

    auth = db.query(AccountTradingAuthorization).filter(
        AccountTradingAuthorization.mt5_account_id == acc.id,
        AccountTradingAuthorization.user_id == user.id,
    ).first()
    auth_mode = auth.mode if (auth and auth.revoked_at is None) else "ANALYSIS_ONLY"

    local_connector = db.query(ConnectorDevice.id).filter(
        ConnectorDevice.user_id == user.id,
        ConnectorDevice.mt5_account_id == acc.id,
    ).first()

    risk = db.query(RiskSetting).filter(RiskSetting.user_id == user.id).first() or RiskSetting(user_id=user.id)

    if local_connector:
        tel = db.query(ConnectorTelemetry).filter(
            ConnectorTelemetry.mt5_account_id == acc.id,
            ConnectorTelemetry.user_id == user.id,
        ).first()
        market_data = json.loads(tel.market_data_json) if tel else {}
        sym_data = market_data.get(req.symbol.upper())
        if not sym_data or not sym_data.get("bars"):
            raise HTTPException(
                status_code=503,
                detail=f"Waiting for market data for {req.symbol.upper()} from your Windows MT5 connector heartbeat.",
            )
        bars_by_tf = sym_data["bars"]
        spec = dict(sym_data.get("spec") or {})
        spec.setdefault("symbol", req.symbol.upper())
        spec.setdefault("spread_pips", float((sym_data.get("tick") or {}).get("spread_pips", 1.2)))
        spec.setdefault("volume_min", 0.01)
        spec.setdefault("volume_max", 10.0)
        spec.setdefault("volume_step", 0.01)
        spec.setdefault("contract_size", 100_000.0)
        spec.setdefault("tick_size", 0.00001)
        spec.setdefault("tick_value", 1.0)
    else:
        pw = decrypt_secret(acc.encrypted_password)
        try:
            worker = MT5WorkerClient(acc.id, acc.login, acc.server, pw)
            bars_by_tf = {tf: worker.rates(req.symbol.upper(), tf, count=220) for tf in ("M5", "M15", "M30", "H1", "H4", "D1")}
            spec = worker.symbol_spec(req.symbol.upper())
        except MT5WorkerUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    sig_data = generate_multi_asset_signal(req.symbol.upper(), bars_by_tf, primary_tf=req.timeframe, spread_pips=spec["spread_pips"])

    open_trades = db.query(Trade).filter(Trade.user_id == user.id, Trade.status == "OPEN").all()
    today_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    today_closed = db.query(Trade).filter(Trade.user_id == user.id, Trade.status == "CLOSED", Trade.closed_at >= today_start).all()
    daily_pnl = sum(t.pnl for t in today_closed)

    rejection_reason = None
    eval_side = (sig_data["direction"] if sig_data["direction"] in ("BUY", "SELL") else sig_data.get("suggested_side", "BUY")).lower()
    feasibility = evaluate_leverage_and_risk(
        account=acc,
        risk=risk,
        symbol=sig_data["symbol"],
        side=eval_side,
        entry_price=sig_data["entry_price"],
        stop_loss=sig_data["stop_loss"],
        spread_pips=spec["spread_pips"],
        symbol_spec=spec,
        open_trades=open_trades,
        daily_realized_pnl=daily_pnl,
        account_auth=auth,
    )
    if sig_data["direction"] in ("BUY", "SELL") and not feasibility.allowed:
        rejection_reason = feasibility.rejection_reason

    if acc.account_mode != "demo":
        rejection_reason = rejection_reason or "LIVE READ-ONLY: analysis & signals enabled; live execution is not certified."
    elif auth_mode == "ANALYSIS_ONLY" or mode == "VIEW_ONLY":
        rejection_reason = rejection_reason or "ANALYSIS_ONLY: analysis & SL/TP advice only (no execution)."
    elif mode == "PAUSE_TRADING":
        rejection_reason = rejection_reason or "PAUSE_TRADING: new entries paused while monitoring open positions."

    sig_data["indicators"]["advice"] = sig_data.get("advice", "")
    sig_data["indicators"]["suggested_side"] = sig_data.get("suggested_side", "BUY")

    sig_row = AISignal(
        user_id=user.id,
        mt5_account_id=acc.id,
        symbol=sig_data["symbol"],
        asset_class=sig_data["asset_class"],
        timeframe=sig_data["timeframe"],
        direction=sig_data["direction"],
        entry_price=sig_data["entry_price"],
        stop_loss=sig_data["stop_loss"],
        take_profit=sig_data["take_profit"],
        rr_ratio=sig_data["rr_ratio"],
        calibrated_probability=sig_data["calibrated_probability"],
        strategy=sig_data["strategy"],
        market_structure_json=json.dumps(sig_data["market_structure"]),
        indicators_json=json.dumps(sig_data["indicators"]),
        rejection_reason=rejection_reason,
    )
    db.add(sig_row)
    db.flush()

    proposal_created = None
    trade_executed = None

    if acc.account_mode == "demo" and auth_mode != "ANALYSIS_ONLY" and mode not in ("VIEW_ONLY", "PAUSE_TRADING") and sig_data["direction"] in ("BUY", "SELL") and feasibility and feasibility.allowed:
        if auth_mode == "MANUAL":
            prop = TradeProposal(
                user_id=user.id,
                mt5_account_id=acc.id,
                signal_id=sig_row.id,
                symbol=sig_data["symbol"],
                side=sig_data["direction"].lower(),
                volume=feasibility.volume,
                entry_price=sig_data["entry_price"],
                stop_loss=sig_data["stop_loss"],
                take_profit=sig_data["take_profit"],
                rr_ratio=sig_data["rr_ratio"] or 2.0,
                calibrated_probability=sig_data["calibrated_probability"],
                margin_required=feasibility.margin_required,
                estimated_risk_amount=feasibility.estimated_risk_amount,
                expires_at=datetime.now(timezone.utc) + timedelta(minutes=settings.proposal_ttl_minutes),
            )
            db.add(prop)
            db.flush()
            proposal_created = prop.id
        elif auth_mode == "AUTOMATIC":
            prop = TradeProposal(
                user_id=user.id,
                mt5_account_id=acc.id,
                signal_id=sig_row.id,
                symbol=sig_data["symbol"],
                side=sig_data["direction"].lower(),
                volume=feasibility.volume,
                entry_price=sig_data["entry_price"],
                stop_loss=sig_data["stop_loss"],
                take_profit=sig_data["take_profit"],
                rr_ratio=sig_data["rr_ratio"] or 2.0,
                calibrated_probability=sig_data["calibrated_probability"],
                margin_required=feasibility.margin_required,
                estimated_risk_amount=feasibility.estimated_risk_amount,
                expires_at=datetime.now(timezone.utc) + timedelta(seconds=60),
            )
            db.add(prop)
            db.flush()
            try:
                command = enqueue_execution_command(
                    db,
                    user_id=user.id,
                    mt5_account_id=acc.id,
                    command_type="PLACE_AUTO_ORDER",
                    payload={
                        "proposal_id": prop.id,
                        "symbol": prop.symbol,
                        "side": prop.side,
                        "volume": float(prop.volume),
                        "stop_loss": float(prop.stop_loss),
                        "take_profit": float(prop.take_profit),
                        "mode": "mt5",
                    },
                    ttl_seconds=60,
                )
                prop.status = "QUEUED"
                proposal_created = prop.id
                realtime_bus.publish_sync(user.id, "execution_queued", {"command_id": command.id, "proposal_id": prop.id, "mode": "AUTOMATIC"})
            except ValueError as exc:
                prop.status = "PENDING"
                prop.rejection_reason = str(exc)
                sig_row.rejection_reason = str(exc)
                rejection_reason = str(exc)

    db.commit()
    realtime_bus.publish_sync(user.id, "ai_signal", {"symbol": sig_data["symbol"], "direction": sig_data["direction"], "proposal_id": proposal_created})
    return {
        "signal_id": sig_row.id,
        "permission_mode": mode,
        "proposal_id": proposal_created,
        "trade_id": trade_executed,
        "rejection_reason": rejection_reason,
        "feasibility": {
            "allowed": feasibility.allowed if feasibility else False,
            "volume": feasibility.volume if feasibility else 0.0,
            "margin_required": feasibility.margin_required if feasibility else 0.0,
            "estimated_risk_amount": feasibility.estimated_risk_amount if feasibility else 0.0,
        },
        **sig_data,
    }


@router.get("/signals")
def list_signals(user: User = Depends(get_verified_user), db: Session = Depends(get_db)) -> dict:
    rows = db.query(AISignal).filter(AISignal.user_id == user.id).order_by(AISignal.created_at.desc()).limit(50).all()
    out = []
    for r in rows:
        ind = json.loads(r.indicators_json or "{}")
        out.append(
            {
                "id": r.id,
                "symbol": r.symbol,
                "asset_class": r.asset_class,
                "timeframe": r.timeframe,
                "direction": r.direction,
                "suggested_side": ind.get("suggested_side", r.direction if r.direction in ("BUY", "SELL") else "BUY"),
                "entry_price": r.entry_price,
                "stop_loss": r.stop_loss,
                "take_profit": r.take_profit,
                "rr_ratio": r.rr_ratio,
                "calibrated_probability": r.calibrated_probability,
                "strategy": r.strategy,
                "advice": ind.get("advice", ""),
                "rejection_reason": r.rejection_reason,
                "created_at": r.created_at.isoformat(),
            }
        )
    return {"signals": out}


@router.post("/signals/{signal_id}/execute")
def execute_signal(
    signal_id: str,
    req: ExecuteSignalRequest,
    user: User = Depends(get_verified_user),
    db: Session = Depends(get_db),
) -> dict:
    perm = db.query(TradingPermission).filter(TradingPermission.user_id == user.id).first()
    perm_mode = perm.mode if perm else "APPROVAL_MODE"
    if perm_mode in ("VIEW_ONLY", "PAUSE_TRADING", "DISCONNECTED"):
        raise HTTPException(status_code=403, detail=f"Execution blocked while permission is {perm_mode}.")

    sig = db.query(AISignal).filter(AISignal.id == signal_id, AISignal.user_id == user.id).first()
    if not sig:
        raise HTTPException(status_code=404, detail="Signal not found.")

    if req.mode in ("mt5", "live"):
        raise HTTPException(
            status_code=409,
            detail="Direct signal execution is disabled. Create a trade proposal and approve it in APPROVAL_MODE; approved demo orders are sent through your Windows connector.",
        )

    side = (req.side or (sig.direction.lower() if sig.direction in ("BUY", "SELL") else "buy")).lower()
    if side not in ("buy", "sell") or sig.stop_loss is None or sig.take_profit is None:
        raise HTTPException(status_code=422, detail="A paper trade requires a valid direction, stop loss and take profit.")
    volume = float(req.volume or 0.01)
    if volume <= 0:
        raise HTTPException(status_code=422, detail="Paper trade volume must be positive.")
    trade = Trade(
        user_id=user.id,
        mt5_account_id=sig.mt5_account_id,
        ticket=None,
        symbol=sig.symbol,
        side=side,
        mode="paper",
        volume=volume,
        entry_price=float(sig.entry_price),
        stop_loss=float(sig.stop_loss),
        take_profit=float(sig.take_profit),
        status="OPEN",
    )
    db.add(trade)
    db.commit()
    db.refresh(trade)
    record_audit(db, "SIGNAL_EXECUTED", "trade", user_id=user.id, resource_id=trade.id, details={"side": side, "mode": "paper"})
    return {"trade_id": trade.id, "ticket": None, "symbol": sig.symbol, "side": side, "entry_price": trade.entry_price, "sl": trade.stop_loss, "tp": trade.take_profit}


@router.get("/proposals")
def list_proposals(user: User = Depends(get_verified_user), db: Session = Depends(get_db)) -> dict:
    now = datetime.now(timezone.utc)
    rows = db.query(TradeProposal).filter(TradeProposal.user_id == user.id).order_by(TradeProposal.created_at.desc()).limit(50).all()
    out = []
    for p in rows:
        exp = p.expires_at if p.expires_at.tzinfo else p.expires_at.replace(tzinfo=timezone.utc)
        if p.status == "PENDING" and exp <= now:
            p.status = "EXPIRED"
            p.rejection_reason = "Proposal TTL elapsed"
        out.append(
            {
                "id": p.id,
                "symbol": p.symbol,
                "side": p.side,
                "volume": p.volume,
                "entry_price": p.entry_price,
                "stop_loss": p.stop_loss,
                "take_profit": p.take_profit,
                "rr_ratio": p.rr_ratio,
                "calibrated_probability": p.calibrated_probability,
                "margin_required": p.margin_required,
                "estimated_risk_amount": p.estimated_risk_amount,
                "status": p.status,
                "rejection_reason": p.rejection_reason,
                "expires_at": exp.isoformat(),
                "created_at": p.created_at.isoformat(),
            }
        )
    db.commit()
    return {"proposals": out}


@router.post("/proposals/{proposal_id}/approve")
def approve_proposal(
    proposal_id: str,
    req: ApproveProposalRequest,
    user: User = Depends(get_verified_user),
    db: Session = Depends(get_db),
) -> dict:
    prop = db.query(TradeProposal).filter(TradeProposal.id == proposal_id, TradeProposal.user_id == user.id).first()
    if not prop:
        raise HTTPException(status_code=404, detail="Proposal not found.")
    if prop.status != "PENDING":
        raise HTTPException(status_code=409, detail=f"Proposal is {prop.status}.")
    exp = prop.expires_at if prop.expires_at.tzinfo else prop.expires_at.replace(tzinfo=timezone.utc)
    if exp <= datetime.now(timezone.utc):
        prop.status = "EXPIRED"
        db.commit()
        raise HTTPException(status_code=409, detail="Proposal has expired.")

    acc = db.query(MT5Account).filter(MT5Account.id == prop.mt5_account_id, MT5Account.user_id == user.id).first()
    if not acc:
        raise HTTPException(status_code=400, detail="MT5 account not found.")

    if req.mode in ("live", "mt5"):
        if acc.account_mode == "live" or req.mode == "live":
            raise HTTPException(status_code=403, detail="Live execution is disabled. Live accounts remain analysis-only.")
        auth = db.query(AccountTradingAuthorization).filter(
            AccountTradingAuthorization.mt5_account_id == acc.id,
            AccountTradingAuthorization.user_id == user.id,
        ).first()
        if not auth or auth.mode != "MANUAL" or auth.revoked_at is not None:
            raise HTTPException(status_code=403, detail="Account authorization must be MANUAL (and not revoked) to approve manual orders.")
        risk = db.query(RiskSetting).filter(RiskSetting.user_id == user.id).first() or RiskSetting(user_id=user.id)
        open_trades = db.query(Trade).filter(Trade.user_id == user.id, Trade.status == "OPEN").all()
        today_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
        today_closed = db.query(Trade).filter(Trade.user_id == user.id, Trade.status == "CLOSED", Trade.closed_at >= today_start).all()
        daily_pnl = sum(t.pnl for t in today_closed)
        spec_fallback = {"volume_min": 0.01, "volume_max": 50.0, "volume_step": 0.01, "contract_size": 100_000.0, "tick_size": 0.00001, "tick_value": 1.0}
        feas = evaluate_leverage_and_risk(
            account=acc,
            risk=risk,
            symbol=prop.symbol,
            side=prop.side.lower(),
            entry_price=float(prop.entry_price),
            stop_loss=float(prop.stop_loss),
            spread_pips=1.0,
            symbol_spec=spec_fallback,
            open_trades=open_trades,
            daily_realized_pnl=daily_pnl,
            account_auth=auth,
        )
        if not feas.allowed:
            raise HTTPException(status_code=400, detail=feas.rejection_reason or "Risk validation failed before execution.")
        if float(prop.volume) > min(float(risk.max_lot_size), float(auth.max_lot_size)):
            raise HTTPException(status_code=400, detail="Proposal volume exceeds maximum permitted lot size.")
        try:
            command = enqueue_execution_command(
                db,
                user_id=user.id,
                mt5_account_id=acc.id,
                command_type="PLACE_APPROVED_ORDER",
                payload={
                    "proposal_id": prop.id,
                    "symbol": prop.symbol,
                    "side": prop.side.lower(),
                    "volume": float(prop.volume),
                    "stop_loss": float(prop.stop_loss),
                    "take_profit": float(prop.take_profit),
                    "mode": "mt5",
                },
                ttl_seconds=60,
            )
        except ValueError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        prop.status = "QUEUED"
        db.commit()
        realtime_bus.publish_sync(user.id, "execution_queued", {"command_id": command.id, "proposal_id": prop.id})
        return {"status": "QUEUED", "command_id": command.id, "proposal_id": prop.id, "message": "Order queued for your Windows connector after final local validation."}

    tr = Trade(
        user_id=user.id,
        mt5_account_id=acc.id,
        proposal_id=prop.id,
        ticket=None,
        symbol=prop.symbol,
        side=prop.side,
        mode="paper",
        volume=prop.volume,
        entry_price=prop.entry_price,
        stop_loss=prop.stop_loss,
        take_profit=prop.take_profit,
        status="OPEN",
    )
    prop.status = "EXECUTED"
    db.add(tr)
    db.commit()
    db.refresh(tr)
    record_audit(db, "PROPOSAL_EXECUTED", "trade", user_id=user.id, resource_id=tr.id, details={"mode": "paper"})
    return {"status": "EXECUTED", "trade_id": tr.id, "entry_price": tr.entry_price}


@router.post("/proposals/{proposal_id}/reject")
def reject_proposal(proposal_id: str, user: User = Depends(get_verified_user), db: Session = Depends(get_db)) -> dict:
    prop = db.query(TradeProposal).filter(TradeProposal.id == proposal_id, TradeProposal.user_id == user.id).first()
    if not prop:
        raise HTTPException(status_code=404, detail="Proposal not found.")
    prop.status = "REJECTED"
    prop.rejection_reason = "Rejected by user"
    db.commit()
    return {"status": "REJECTED"}


@router.get("/trades")
def list_trades(user: User = Depends(get_verified_user), db: Session = Depends(get_db)) -> dict:
    rows = db.query(Trade).filter(Trade.user_id == user.id).order_by(Trade.opened_at.desc()).limit(100).all()
    return {
        "trades": [
            {
                "id": t.id,
                "symbol": t.symbol,
                "side": t.side,
                "mode": t.mode,
                "volume": t.volume,
                "entry_price": t.entry_price,
                "stop_loss": t.stop_loss,
                "take_profit": t.take_profit,
                "exit_price": t.exit_price,
                "pnl": t.pnl,
                "status": t.status,
                "opened_at": t.opened_at.isoformat(),
            }
            for t in rows
        ]
    }


@router.get("/performance")
def my_performance(user: User = Depends(get_verified_user), db: Session = Depends(get_db)) -> dict:
    closed = db.query(Trade).filter(Trade.user_id == user.id, Trade.status == "CLOSED").all()
    wins = [t for t in closed if t.pnl > 0]
    losses = [t for t in closed if t.pnl <= 0]
    gp = sum(t.pnl for t in wins)
    gl = abs(sum(t.pnl for t in losses))
    return {
        "closed_trades": len(closed),
        "win_rate": round((len(wins) / len(closed) * 100.0) if closed else 0.0, 2),
        "profit_factor": round((gp / gl) if gl > 0 else gp, 2),
        "total_pnl": round(sum(t.pnl for t in closed), 2),
    }


@router.post("/backtest")
def run_user_backtest(req: BacktestRequest, user: User = Depends(get_verified_user), db: Session = Depends(get_db)) -> dict:
    acc = db.query(MT5Account).filter(MT5Account.user_id == user.id).first()
    if not acc or acc.connection_status != "CONNECTED":
        raise HTTPException(status_code=400, detail="Connect your MT5 account to fetch real historical bars for backtesting.")
    pw = decrypt_secret(acc.encrypted_password)
    try:
        worker = MT5WorkerClient(acc.id, acc.login, acc.server, pw)
        bars = worker.rates(req.symbol.upper(), req.timeframe, count=req.bars_count)
    except MT5WorkerUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    res = run_advanced_backtest(
        symbol=req.symbol.upper(),
        timeframe=req.timeframe,
        bars=bars,
        initial_balance=req.initial_balance,
        leverage=req.leverage,
        risk_per_trade_pct=req.risk_per_trade_pct,
        spread_pips=req.spread_pips,
    )
    run_row = BacktestRun(
        user_id=user.id,
        symbol=res["symbol"],
        timeframe=res["timeframe"],
        bars_tested=res["bars_tested"],
        initial_balance=res["initial_balance"],
        leverage=res["leverage"],
        total_trades=res["total_trades"],
        win_rate=res["win_rate"],
        profit_factor=res["profit_factor"],
        max_drawdown_pct=res["max_drawdown_pct"],
        sharpe_ratio=res["sharpe_ratio"],
        expected_value=res["expected_value"],
        monte_carlo_p95_dd=res["monte_carlo_p95_dd"],
        walk_forward_json=json.dumps(res["walk_forward"]),
        equity_curve_json=json.dumps(res["equity_curve"]),
    )
    db.add(run_row)
    db.commit()
    return {"id": run_row.id, **res}


@router.get("/backtests")
def list_user_backtests(user: User = Depends(get_verified_user), db: Session = Depends(get_db)) -> dict:
    rows = db.query(BacktestRun).filter(BacktestRun.user_id == user.id).order_by(BacktestRun.created_at.desc()).limit(20).all()
    return {
        "backtests": [
            {
                "id": r.id,
                "symbol": r.symbol,
                "timeframe": r.timeframe,
                "bars_tested": r.bars_tested,
                "total_trades": r.total_trades,
                "win_rate": r.win_rate,
                "profit_factor": r.profit_factor,
                "max_drawdown_pct": r.max_drawdown_pct,
                "sharpe_ratio": r.sharpe_ratio,
                "expected_value": r.expected_value,
                "monte_carlo_p95_dd": r.monte_carlo_p95_dd,
                "walk_forward": json.loads(r.walk_forward_json),
                "equity_curve": json.loads(r.equity_curve_json),
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ]
    }
