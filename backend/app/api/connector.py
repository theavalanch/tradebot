from __future__ import annotations

import hashlib
import json
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_verified_user
from app.core.database import get_db
from app.models.domain import (
    AccountTradingAuthorization,
    AuditLog,
    ConnectorDevice,
    ConnectorTelemetry,
    ExecutionCommand,
    MT5Account,
    RiskSetting,
    Trade,
    TradeProposal,
    TradingPermission,
    User,
)
from app.services.redis_bus import realtime_bus

router = APIRouter(prefix="/api/connector", tags=["connector"])


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class RegisterConnectorRequest(BaseModel):
    mt5_account_id: str
    name: str = Field(default="Windows MT5 Connector", min_length=2, max_length=100)


class HeartbeatRequest(BaseModel):
    terminal_connected: bool
    account_login: str = Field(default="", max_length=64)
    broker_server: str = Field(default="", max_length=120)
    balance: float = Field(ge=0)
    equity: float = Field(ge=0)
    margin_free: float = Field(ge=0)
    margin_used: float | None = Field(default=None, ge=0)
    leverage: int | None = Field(default=None, ge=1, le=5000)
    currency: str | None = Field(default=None, max_length=12)
    account_mode: str | None = Field(default=None, pattern="^(demo|live)$")
    terminal_version: str | None = Field(default=None, max_length=64)
    error: str | None = Field(default=None, max_length=500)
    open_positions: list[dict[str, Any]] | None = None
    historical_deals: list[dict[str, Any]] | None = None
    market_data: dict[str, Any] | None = None


class TradingAuthorizationRequest(BaseModel):
    mode: str = Field(pattern="^(ANALYSIS_ONLY|MANUAL|AUTOMATIC)$")
    max_lot_size: float = Field(default=0.01, gt=0, le=50)
    risk_per_trade_pct: float = Field(default=0.5, gt=0, le=5)
    max_daily_loss_pct: float = Field(default=2.0, gt=0, le=20)
    max_open_positions: int = Field(default=1, ge=1, le=20)
    allowed_instruments: list[str] = Field(default_factory=lambda: ["EURUSD", "GBPUSD"], max_length=100)
    confirm: bool = False
    confirm_phrase: str = Field(default="", max_length=64)


class ExecutionReportRequest(BaseModel):
    command_id: str
    outcome: str = Field(pattern="^(EXECUTED|PARTIALLY_FILLED|FAILED|REJECTED)$")
    broker_ticket: int | None = None
    message: str = Field(default="", max_length=1000)
    broker_result: dict = Field(default_factory=dict)


class ReconcileReportRequest(BaseModel):
    command_id: str
    found: bool
    broker_ticket: int | None = None
    filled_volume: float | None = None
    price: float | None = None
    message: str = Field(default="", max_length=1000)


def _device_from_token(authorization: str | None, db: Session) -> ConnectorDevice:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Connector token required.")
    token = authorization[7:].strip()
    if len(token) < 32:
        raise HTTPException(status_code=401, detail="Invalid connector token.")
    device = db.query(ConnectorDevice).filter(ConnectorDevice.token_hash == digest(token)).first()
    if not device:
        raise HTTPException(status_code=401, detail="Invalid connector token.")
    return device


def _cancel_pending_for_account(db: Session, user_id: str, account_id: str, reason: str) -> None:
    now = utcnow()
    cmds = db.query(ExecutionCommand).filter(
        ExecutionCommand.user_id == user_id,
        ExecutionCommand.mt5_account_id == account_id,
        ExecutionCommand.status == "PENDING",
    ).all()
    for c in cmds:
        c.status = "CANCELLED"
        c.result_json = json.dumps({"message": reason})
        c.completed_at = now
    props = db.query(TradeProposal).filter(
        TradeProposal.user_id == user_id,
        TradeProposal.mt5_account_id == account_id,
        TradeProposal.status.in_(("PENDING", "QUEUED")),
    ).all()
    for p in props:
        p.status = "REJECTED"
        p.rejection_reason = reason


@router.get("/accounts/{account_id}/authorization")
def get_account_authorization(account_id: str, user: User = Depends(get_verified_user), db: Session = Depends(get_db)) -> dict:
    account = db.query(MT5Account).filter(MT5Account.id == account_id, MT5Account.user_id == user.id).first()
    if not account:
        raise HTTPException(status_code=404, detail="MT5 account not found.")
    auth = db.query(AccountTradingAuthorization).filter(
        AccountTradingAuthorization.mt5_account_id == account.id,
        AccountTradingAuthorization.user_id == user.id,
    ).first()
    if not auth:
        return {
            "mt5_account_id": account.id,
            "mode": "ANALYSIS_ONLY",
            "authorized": False,
            "account_mode": account.account_mode,
            "max_lot_size": 0.01,
            "risk_per_trade_pct": 0.5,
            "max_daily_loss_pct": 2.0,
            "max_open_positions": 1,
            "allowed_instruments": ["EURUSD", "GBPUSD"],
            "live_execution_certified": False,
        }
    return {
        "mt5_account_id": account.id,
        "mode": auth.mode,
        "authorized": auth.mode != "ANALYSIS_ONLY" and auth.revoked_at is None,
        "account_mode": account.account_mode,
        "max_lot_size": auth.max_lot_size,
        "risk_per_trade_pct": auth.risk_per_trade_pct,
        "max_daily_loss_pct": auth.max_daily_loss_pct,
        "max_open_positions": auth.max_open_positions,
        "allowed_instruments": json.loads(auth.allowed_instruments_json),
        "consented_at": auth.consented_at.isoformat() if auth.consented_at else None,
        "revoked_at": auth.revoked_at.isoformat() if auth.revoked_at else None,
        "live_execution_certified": False,
    }


@router.put("/accounts/{account_id}/authorization")
def set_account_authorization(account_id: str, req: TradingAuthorizationRequest, user: User = Depends(get_verified_user), db: Session = Depends(get_db)) -> dict:
    account = db.query(MT5Account).filter(MT5Account.id == account_id, MT5Account.user_id == user.id).first()
    if not account:
        raise HTTPException(status_code=404, detail="MT5 account not found.")
    if req.mode != "ANALYSIS_ONLY" and not req.confirm:
        raise HTTPException(status_code=400, detail="Explicit confirmation is required to grant trading permission.")
    if account.account_mode != "demo" and req.mode in ("MANUAL", "AUTOMATIC"):
        raise HTTPException(status_code=403, detail=f"{req.mode} live execution is not certified yet. Live accounts remain analysis-only.")

    auth = db.query(AccountTradingAuthorization).filter(
        AccountTradingAuthorization.mt5_account_id == account.id,
        AccountTradingAuthorization.user_id == user.id,
    ).first()

    if auth and auth.mode == "MANUAL" and req.mode == "AUTOMATIC":
        if req.confirm_phrase.strip().upper() != "ENABLE AUTOMATIC":
            raise HTTPException(
                status_code=400,
                detail="Switching from MANUAL to AUTOMATIC requires fresh confirmation: set confirm_phrase='ENABLE AUTOMATIC'.",
            )

    if not auth:
        auth = AccountTradingAuthorization(user_id=user.id, mt5_account_id=account.id)
        db.add(auth)

    auth.mode = req.mode
    auth.max_lot_size = req.max_lot_size
    auth.risk_per_trade_pct = req.risk_per_trade_pct
    auth.max_daily_loss_pct = req.max_daily_loss_pct
    auth.max_open_positions = req.max_open_positions
    auth.allowed_instruments_json = json.dumps(sorted({s.strip().upper() for s in req.allowed_instruments if s.strip()}))
    auth.consented_at = utcnow() if req.mode != "ANALYSIS_ONLY" else None
    auth.revoked_at = utcnow() if req.mode == "ANALYSIS_ONLY" else None
    auth.consent_version = (auth.consent_version or 0) + 1

    if req.mode == "ANALYSIS_ONLY":
        _cancel_pending_for_account(db, user.id, account.id, "Trading authorization revoked by user.")

    # Keep user-level TradingPermission synchronized for UI compatibility
    perm = db.query(TradingPermission).filter(TradingPermission.user_id == user.id).first()
    if perm:
        perm.mode = "AUTO_TRADE" if req.mode == "AUTOMATIC" else ("APPROVAL_MODE" if req.mode == "MANUAL" else "VIEW_ONLY")

    db.add(
        AuditLog(
            user_id=user.id,
            actor_id=user.id,
            action="ACCOUNT_TRADING_AUTHORIZATION_UPDATED",
            resource_type="mt5_account",
            resource_id=account.id,
            details_json=json.dumps({"mode": req.mode, "account_mode": account.account_mode}),
        )
    )
    db.commit()
    realtime_bus.publish_sync(user.id, "authorization_updated", {"mt5_account_id": account.id, "mode": req.mode})
    return get_account_authorization(account_id=account_id, user=user, db=db)


@router.post("/accounts/{account_id}/revoke")
def revoke_account_authorization(account_id: str, user: User = Depends(get_verified_user), db: Session = Depends(get_db)) -> dict:
    return set_account_authorization(
        account_id=account_id,
        req=TradingAuthorizationRequest(mode="ANALYSIS_ONLY", confirm=True),
        user=user,
        db=db,
    )


@router.post("/register")
def register_connector(req: RegisterConnectorRequest, user: User = Depends(get_verified_user), db: Session = Depends(get_db)) -> dict:
    account = db.query(MT5Account).filter(MT5Account.id == req.mt5_account_id, MT5Account.user_id == user.id).first()
    if not account:
        raise HTTPException(status_code=404, detail="MT5 account not found for this user.")
    raw_token = secrets.token_urlsafe(48)
    device = ConnectorDevice(user_id=user.id, mt5_account_id=account.id, name=req.name.strip(), token_hash=digest(raw_token))
    db.add(device)
    db.commit()
    db.refresh(device)
    return {"device_id": device.id, "connector_token": raw_token, "warning": "Copy this token now. It will not be shown again."}


@router.get("/verify")
def verify_connector(authorization: str | None = Header(default=None), db: Session = Depends(get_db)) -> dict:
    device = _device_from_token(authorization, db)
    account = db.query(MT5Account).filter(MT5Account.id == device.mt5_account_id, MT5Account.user_id == device.user_id).first()
    if not account:
        raise HTTPException(status_code=404, detail="Linked account no longer exists.")
    return {
        "authenticated": True,
        "device_id": device.id,
        "device_name": device.name,
        "mt5_account_id": account.id,
        "login": account.login,
        "server": account.server,
        "account_mode": account.account_mode,
    }


@router.post("/heartbeat")
def heartbeat(req: HeartbeatRequest, authorization: str | None = Header(default=None), db: Session = Depends(get_db)) -> dict:
    device = _device_from_token(authorization, db)
    account = db.query(MT5Account).filter(MT5Account.id == device.mt5_account_id, MT5Account.user_id == device.user_id).first()
    if not account:
        raise HTTPException(status_code=404, detail="Linked account no longer exists.")
    if req.terminal_connected and (not req.account_login or not req.broker_server):
        raise HTTPException(status_code=422, detail="Connected MT5 terminal must provide its account login and broker server.")
    if req.terminal_connected and (req.account_login != account.login or req.broker_server != account.server):
        device.status = "ERROR"
        device.last_error = "Connector account identity does not match the linked account."
        db.commit()
        raise HTTPException(status_code=409, detail=device.last_error)

    now = utcnow()
    device.last_heartbeat_at = now
    device.status = "ONLINE" if req.terminal_connected else "OFFLINE"
    device.last_error = req.error if not req.terminal_connected else None
    account.connection_status = "CONNECTED" if req.terminal_connected else "DISCONNECTED"
    account.balance = req.balance
    account.equity = req.equity
    account.margin_free = req.margin_free
    if req.margin_used is not None:
        account.margin_used = req.margin_used
    if req.leverage is not None:
        account.leverage = req.leverage
    if req.currency:
        account.currency = req.currency
    if req.account_mode in ("demo", "live"):
        account.account_mode = req.account_mode
        if account.account_mode == "live":
            # Safety: if terminal reports live mode, ensure authorization is forced to ANALYSIS_ONLY
            auth = db.query(AccountTradingAuthorization).filter(
                AccountTradingAuthorization.mt5_account_id == account.id,
                AccountTradingAuthorization.user_id == account.user_id,
            ).first()
            if auth and auth.mode != "ANALYSIS_ONLY":
                auth.mode = "ANALYSIS_ONLY"
                auth.revoked_at = now
    account.last_heartbeat_at = now
    account.last_error = device.last_error

    if req.open_positions is not None or req.historical_deals is not None or req.market_data is not None:
        tel = db.query(ConnectorTelemetry).filter(ConnectorTelemetry.mt5_account_id == account.id).first()
        if not tel:
            tel = ConnectorTelemetry(user_id=account.user_id, mt5_account_id=account.id)
            db.add(tel)
        if req.open_positions is not None:
            tel.open_positions_json = json.dumps(req.open_positions)
        if req.historical_deals is not None:
            tel.historical_deals_json = json.dumps(req.historical_deals)
        if req.market_data is not None:
            existing_md = json.loads(tel.market_data_json or "{}")
            existing_md.update(req.market_data)
            tel.market_data_json = json.dumps(existing_md)

    db.commit()
    realtime_bus.publish_sync(device.user_id, "connector_status", {"device_id": device.id, "status": device.status, "last_heartbeat_at": now.isoformat()})
    return {"accepted": True, "status": device.status, "server_time": now.isoformat()}


@router.post("/commands/pull")
def pull_commands(authorization: str | None = Header(default=None), db: Session = Depends(get_db)) -> dict:
    device = _device_from_token(authorization, db)
    now = utcnow()
    if device.status != "ONLINE" or not device.last_heartbeat_at or now - as_utc(device.last_heartbeat_at) > timedelta(seconds=60):
        device.status = "OFFLINE"
        db.commit()
        return {"commands": [], "trading_paused": True, "reason": "Connector heartbeat is stale or offline."}

    stale = db.query(ExecutionCommand).filter(
        ExecutionCommand.user_id == device.user_id,
        ExecutionCommand.mt5_account_id == device.mt5_account_id,
        ExecutionCommand.status == "PENDING",
        ExecutionCommand.expires_at <= now,
    ).all()
    for item in stale:
        item.status = "EXPIRED"
        item.completed_at = now
        payload = json.loads(item.payload_json or "{}")
        if payload.get("proposal_id"):
            prop = db.query(TradeProposal).filter(TradeProposal.id == payload["proposal_id"]).first()
            if prop and prop.status == "QUEUED":
                prop.status = "EXPIRED"
                prop.rejection_reason = "Command expired before connector execution."

    abandoned_claims = db.query(ExecutionCommand).filter(
        ExecutionCommand.connector_device_id == device.id,
        ExecutionCommand.status == "CLAIMED",
        ExecutionCommand.claimed_at <= now - timedelta(seconds=60),
    ).all()
    for item in abandoned_claims:
        item.status = "RECONCILIATION_REQUIRED"
        item.result_json = json.dumps({"message": "Connector lease expired. Broker state must be reconciled before any retry."})
        item.completed_at = now
    if abandoned_claims:
        db.flush()

    reconcile_cmds = db.query(ExecutionCommand).filter(
        ExecutionCommand.connector_device_id == device.id,
        ExecutionCommand.status == "RECONCILIATION_REQUIRED",
    ).all()
    reconcile_list = [
        {"command_id": c.id, "command_type": c.command_type, "payload": json.loads(c.payload_json)}
        for c in reconcile_cmds
    ]

    risk = db.query(RiskSetting).filter(RiskSetting.user_id == device.user_id).first()
    account = db.query(MT5Account).filter(MT5Account.id == device.mt5_account_id, MT5Account.user_id == device.user_id).first()
    auth = db.query(AccountTradingAuthorization).filter(
        AccountTradingAuthorization.user_id == device.user_id,
        AccountTradingAuthorization.mt5_account_id == device.mt5_account_id,
    ).first()

    # Always allow read-only SYNC_POSITIONS even on ANALYSIS_ONLY or live accounts
    sync_cmd = db.query(ExecutionCommand).filter(
        ExecutionCommand.user_id == device.user_id,
        ExecutionCommand.mt5_account_id == device.mt5_account_id,
        ExecutionCommand.status == "PENDING",
        ExecutionCommand.command_type == "SYNC_POSITIONS",
        ExecutionCommand.expires_at > now,
    ).order_by(ExecutionCommand.created_at.asc()).first()
    if sync_cmd:
        sync_cmd.connector_device_id = device.id
        sync_cmd.status = "CLAIMED"
        sync_cmd.claimed_at = now
        db.commit()
        return {
            "commands": [{"command_id": sync_cmd.id, "command_type": sync_cmd.command_type, "payload": json.loads(sync_cmd.payload_json), "expires_at": sync_cmd.expires_at.isoformat()}],
            "reconcile_commands": reconcile_list,
            "trading_paused": auth is None or auth.mode == "ANALYSIS_ONLY" or account is None or account.account_mode != "demo",
        }

    if not account or account.account_mode != "demo" or not auth or auth.mode == "ANALYSIS_ONLY" or auth.revoked_at is not None or (risk and risk.emergency_stop):
        db.commit()
        return {
            "commands": [],
            "reconcile_commands": reconcile_list,
            "trading_paused": True,
            "reason": "This account has no valid demo trading authorization or is blocked by safety settings.",
        }

    mgmt_types = {"CLOSE_POSITION", "MODIFY_SL_TP", "MOVE_BREAKEVEN"}
    order_types = {"PLACE_APPROVED_ORDER"} if auth.mode == "MANUAL" else {"PLACE_AUTO_ORDER"}
    allowed_types = order_types | mgmt_types

    command = db.query(ExecutionCommand).filter(
        ExecutionCommand.user_id == device.user_id,
        ExecutionCommand.mt5_account_id == device.mt5_account_id,
        ExecutionCommand.status == "PENDING",
        ExecutionCommand.command_type.in_(allowed_types),
        ExecutionCommand.expires_at > now,
    ).order_by(ExecutionCommand.created_at.asc()).with_for_update(skip_locked=True).first()

    if not command:
        db.commit()
        return {"commands": [], "reconcile_commands": reconcile_list, "trading_paused": False}

    payload = json.loads(command.payload_json)
    if command.command_type in order_types:
        requested_symbol = str(payload.get("symbol", "")).upper()
        requested_volume = float(payload.get("volume", 0) or 0)
        permitted_symbols = {s.upper() for s in json.loads(auth.allowed_instruments_json)}
        if requested_symbol not in permitted_symbols or requested_volume <= 0 or requested_volume > auth.max_lot_size:
            command.status = "REJECTED"
            command.result_json = json.dumps({"message": "Order exceeds this account's explicit authorization limits."})
            command.completed_at = now
            db.commit()
            return {"commands": [], "reconcile_commands": reconcile_list, "trading_paused": True, "reason": "Queued order exceeded account authorization limits and was rejected."}

    command.connector_device_id = device.id
    command.status = "CLAIMED"
    command.claimed_at = now
    db.commit()
    return {
        "commands": [{"command_id": command.id, "command_type": command.command_type, "payload": payload, "expires_at": command.expires_at.isoformat()}],
        "reconcile_commands": reconcile_list,
        "trading_paused": False,
    }


@router.post("/executions/report")
def report_execution(req: ExecutionReportRequest, authorization: str | None = Header(default=None), db: Session = Depends(get_db)) -> dict:
    device = _device_from_token(authorization, db)
    command = db.query(ExecutionCommand).filter(
        ExecutionCommand.id == req.command_id,
        ExecutionCommand.connector_device_id == device.id,
        ExecutionCommand.user_id == device.user_id,
    ).first()
    if not command:
        raise HTTPException(status_code=404, detail="Execution command not found for this connector.")
    if command.status in {"EXECUTED", "PARTIALLY_FILLED", "FAILED", "REJECTED", "EXPIRED", "CANCELLED", "RECONCILIATION_REQUIRED"}:
        return {"accepted": True, "status": command.status, "duplicate_report": True}
    if command.status != "CLAIMED":
        raise HTTPException(status_code=409, detail=f"Command is not claimed (status={command.status}).")

    payload = json.loads(command.payload_json)
    result = req.broker_result or {}

    if command.command_type in {"CLOSE_POSITION", "MODIFY_SL_TP", "MOVE_BREAKEVEN", "SYNC_POSITIONS"}:
        if req.outcome == "EXECUTED" and command.command_type == "CLOSE_POSITION":
            ticket = payload.get("ticket")
            tr = db.query(Trade).filter(Trade.user_id == device.user_id, Trade.ticket == ticket, Trade.status == "OPEN").first()
            if tr:
                tr.status = "CLOSED"
                tr.exit_price = float(result.get("closed_price") or tr.entry_price)
                tr.closed_at = utcnow()
        elif req.outcome == "EXECUTED" and command.command_type in {"MODIFY_SL_TP", "MOVE_BREAKEVEN"}:
            ticket = payload.get("ticket")
            tr = db.query(Trade).filter(Trade.user_id == device.user_id, Trade.ticket == ticket, Trade.status == "OPEN").first()
            if tr:
                if payload.get("stop_loss") is not None:
                    tr.stop_loss = float(payload["stop_loss"])
                if payload.get("take_profit") is not None:
                    tr.take_profit = float(payload["take_profit"])
        command.status = req.outcome
        command.result_json = json.dumps({"broker_ticket": req.broker_ticket, "message": req.message, "broker_result": result})
        command.completed_at = utcnow()
        db.commit()
        realtime_bus.publish_sync(device.user_id, "execution_result", {"command_id": command.id, "status": command.status, "message": req.message})
        return {"accepted": True, "status": command.status}

    if req.outcome in {"EXECUTED", "PARTIALLY_FILLED"}:
        if not req.broker_ticket:
            raise HTTPException(status_code=422, detail="An executed order report must include its broker ticket.")
        if payload.get("mode") != "mt5" or not payload.get("proposal_id"):
            raise HTTPException(status_code=422, detail="Unsupported execution payload.")
        proposal = db.query(TradeProposal).filter(
            TradeProposal.id == payload["proposal_id"],
            TradeProposal.user_id == device.user_id,
            TradeProposal.mt5_account_id == device.mt5_account_id,
        ).with_for_update().first()
        if not proposal:
            raise HTTPException(status_code=404, detail="Linked trade proposal not found.")
        filled_vol = float(result.get("filled_volume") or result.get("volume") or proposal.volume)
        is_partial = req.outcome == "PARTIALLY_FILLED" or filled_vol + 1e-6 < float(proposal.volume)
        final_outcome = "PARTIALLY_FILLED" if is_partial else "EXECUTED"

        existing = db.query(Trade).filter(Trade.proposal_id == proposal.id).first()
        if not existing:
            fill_price = float(result.get("price") or proposal.entry_price)
            trade = Trade(
                user_id=device.user_id,
                mt5_account_id=device.mt5_account_id,
                proposal_id=proposal.id,
                ticket=req.broker_ticket,
                symbol=proposal.symbol,
                side=proposal.side,
                mode="mt5",
                volume=filled_vol,
                entry_price=fill_price,
                stop_loss=proposal.stop_loss,
                take_profit=proposal.take_profit,
                status="OPEN",
            )
            db.add(trade)
        proposal.status = final_outcome
        proposal.rejection_reason = f"Partial fill: {filled_vol}/{proposal.volume} lots." if is_partial else None
        command.status = final_outcome
    else:
        is_reconcile = req.outcome == "FAILED" and bool(result.get("reconciliation_required"))
        if payload.get("proposal_id") and not is_reconcile:
            proposal = db.query(TradeProposal).filter(
                TradeProposal.id == payload["proposal_id"],
                TradeProposal.user_id == device.user_id,
            ).first()
            if proposal and proposal.status == "QUEUED":
                proposal.status = "FAILED"
                proposal.rejection_reason = req.message or "Connector could not execute the order."
        command.status = "RECONCILIATION_REQUIRED" if is_reconcile else req.outcome

    command.result_json = json.dumps({"broker_ticket": req.broker_ticket, "message": req.message, "broker_result": result})
    command.completed_at = utcnow()
    db.commit()
    realtime_bus.publish_sync(device.user_id, "execution_result", {"command_id": command.id, "status": command.status, "message": req.message})
    return {"accepted": True, "status": command.status}


@router.post("/reconcile")
def reconcile_command(req: ReconcileReportRequest, authorization: str | None = Header(default=None), db: Session = Depends(get_db)) -> dict:
    device = _device_from_token(authorization, db)
    command = db.query(ExecutionCommand).filter(
        ExecutionCommand.id == req.command_id,
        ExecutionCommand.connector_device_id == device.id,
        ExecutionCommand.user_id == device.user_id,
    ).first()
    if not command:
        raise HTTPException(status_code=404, detail="Command not found.")
    if command.status != "RECONCILIATION_REQUIRED":
        return {"accepted": True, "status": command.status, "already_resolved": True}

    payload = json.loads(command.payload_json)
    if req.found and req.broker_ticket:
        if payload.get("proposal_id"):
            proposal = db.query(TradeProposal).filter(TradeProposal.id == payload["proposal_id"]).first()
            if proposal:
                filled_vol = float(req.filled_volume or proposal.volume)
                is_partial = filled_vol + 1e-6 < float(proposal.volume)
                if not db.query(Trade).filter(Trade.proposal_id == proposal.id).first():
                    db.add(
                        Trade(
                            user_id=device.user_id,
                            mt5_account_id=device.mt5_account_id,
                            proposal_id=proposal.id,
                            ticket=req.broker_ticket,
                            symbol=proposal.symbol,
                            side=proposal.side,
                            mode="mt5",
                            volume=filled_vol,
                            entry_price=float(req.price or proposal.entry_price),
                            stop_loss=proposal.stop_loss,
                            take_profit=proposal.take_profit,
                            status="OPEN",
                        )
                    )
                proposal.status = "PARTIALLY_FILLED" if is_partial else "EXECUTED"
                command.status = proposal.status
        else:
            command.status = "EXECUTED"
    else:
        if payload.get("proposal_id"):
            proposal = db.query(TradeProposal).filter(TradeProposal.id == payload["proposal_id"]).first()
            if proposal and proposal.status == "QUEUED":
                proposal.status = "FAILED"
                proposal.rejection_reason = req.message or "Reconciliation confirmed order was not placed at broker."
        command.status = "FAILED"

    command.result_json = json.dumps({"reconciled": True, "found": req.found, "broker_ticket": req.broker_ticket, "message": req.message})
    command.completed_at = utcnow()
    db.commit()
    return {"accepted": True, "status": command.status}


@router.get("/commands")
def list_execution_commands(user: User = Depends(get_verified_user), db: Session = Depends(get_db)) -> dict:
    rows = db.query(ExecutionCommand).filter(ExecutionCommand.user_id == user.id).order_by(ExecutionCommand.created_at.desc()).limit(50).all()
    return {
        "commands": [
            {
                "id": c.id,
                "mt5_account_id": c.mt5_account_id,
                "command_type": c.command_type,
                "status": c.status,
                "payload": json.loads(c.payload_json),
                "result": json.loads(c.result_json) if c.result_json else None,
                "expires_at": c.expires_at.isoformat(),
                "created_at": c.created_at.isoformat(),
                "completed_at": c.completed_at.isoformat() if c.completed_at else None,
            }
            for c in rows
        ]
    }


@router.get("/status")
def connector_status(user: User = Depends(get_verified_user), db: Session = Depends(get_db)) -> dict:
    device = db.query(ConnectorDevice).filter(ConnectorDevice.user_id == user.id).order_by(ConnectorDevice.created_at.desc()).first()
    if not device:
        return {"connected": False, "status": "NOT_REGISTERED", "alert": "Install and register your Acebot Windows connector."}
    stale = not device.last_heartbeat_at or utcnow() - as_utc(device.last_heartbeat_at) > timedelta(seconds=60)
    if stale and device.status == "ONLINE":
        device.status = "OFFLINE"
        db.commit()
    return {
        "connected": device.status == "ONLINE" and not stale,
        "status": "OFFLINE" if stale else device.status,
        "last_heartbeat_at": device.last_heartbeat_at.isoformat() if device.last_heartbeat_at else None,
        "alert": "Acebot paused new trades because your MT5 connector is offline. Trading will resume after reconnection and fresh validation." if stale else None,
    }
