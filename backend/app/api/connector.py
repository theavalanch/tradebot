from __future__ import annotations

import hashlib
import json
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_verified_user
from app.core.database import get_db
from app.models.domain import ConnectorDevice, ExecutionCommand, MT5Account, RiskSetting, TradingPermission, User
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
    terminal_version: str | None = Field(default=None, max_length=64)
    error: str | None = Field(default=None, max_length=500)


class ExecutionReportRequest(BaseModel):
    command_id: str
    outcome: str = Field(pattern="^(EXECUTED|FAILED|REJECTED)$")
    broker_ticket: int | None = None
    message: str = Field(default="", max_length=1000)
    broker_result: dict = Field(default_factory=dict)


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
    device.last_heartbeat_at = utcnow()
    device.status = "ONLINE" if req.terminal_connected else "OFFLINE"
    device.last_error = req.error if not req.terminal_connected else None
    account.connection_status = "CONNECTED" if req.terminal_connected else "DISCONNECTED"
    account.balance = req.balance
    account.equity = req.equity
    account.margin_free = req.margin_free
    account.last_heartbeat_at = device.last_heartbeat_at
    account.last_error = device.last_error
    db.commit()
    realtime_bus.publish_sync(device.user_id, "connector_status", {"device_id": device.id, "status": device.status, "last_heartbeat_at": device.last_heartbeat_at.isoformat()})
    return {"accepted": True, "status": device.status, "server_time": utcnow().isoformat()}


@router.post("/commands/pull")
def pull_commands(authorization: str | None = Header(default=None), db: Session = Depends(get_db)) -> dict:
    device = _device_from_token(authorization, db)
    now = utcnow()
    if device.status != "ONLINE" or not device.last_heartbeat_at or now - as_utc(device.last_heartbeat_at) > timedelta(seconds=60):
        device.status = "OFFLINE"
        db.commit()
        return {"commands": [], "trading_paused": True, "reason": "Connector heartbeat is stale or offline."}
    # Expire stale commands rather than replaying them after a reconnect.
    stale = db.query(ExecutionCommand).filter(ExecutionCommand.connector_device_id == device.id, ExecutionCommand.status == "PENDING", ExecutionCommand.expires_at <= now).all()
    for item in stale:
        item.status = "EXPIRED"
        item.completed_at = now
    # Never replay a command after a worker lease expires: the broker may have
    # accepted it before the connector disconnected. Reconciliation is required.
    abandoned_claims = db.query(ExecutionCommand).filter(
        ExecutionCommand.connector_device_id == device.id,
        ExecutionCommand.status == "CLAIMED",
        ExecutionCommand.claimed_at <= now - timedelta(seconds=60),
    ).all()
    for item in abandoned_claims:
        item.status = "RECONCILIATION_REQUIRED"
        item.result_json = json.dumps({"message": "Connector lease expired. Broker state must be reconciled before any retry."})
        item.completed_at = now
    permission = db.query(TradingPermission).filter(TradingPermission.user_id == device.user_id).first()
    risk = db.query(RiskSetting).filter(RiskSetting.user_id == device.user_id).first()
    if not permission or permission.mode in {"DISCONNECTED", "PAUSE_TRADING", "VIEW_ONLY", "SIGNAL_MODE"} or (risk and risk.emergency_stop):
        db.commit()
        return {"commands": [], "trading_paused": True, "reason": "Trading permission or emergency-stop settings currently block execution."}
    allowed_types = {"PLACE_APPROVED_ORDER"} if permission.mode == "APPROVAL_MODE" else {"PLACE_AUTO_ORDER"} if permission.mode == "AUTO_TRADE" else set()
    command = db.query(ExecutionCommand).filter(ExecutionCommand.user_id == device.user_id, ExecutionCommand.mt5_account_id == device.mt5_account_id, ExecutionCommand.status == "PENDING", ExecutionCommand.command_type.in_(allowed_types), ExecutionCommand.expires_at > now).order_by(ExecutionCommand.created_at.asc()).with_for_update(skip_locked=True).first()
    if not command:
        db.commit()
        return {"commands": [], "trading_paused": False}
    command.connector_device_id = device.id
    command.status = "CLAIMED"
    command.claimed_at = now
    db.commit()
    return {"commands": [{"command_id": command.id, "command_type": command.command_type, "payload": json.loads(command.payload_json), "expires_at": command.expires_at.isoformat()}], "trading_paused": False}


@router.post("/executions/report")
def report_execution(req: ExecutionReportRequest, authorization: str | None = Header(default=None), db: Session = Depends(get_db)) -> dict:
    device = _device_from_token(authorization, db)
    command = db.query(ExecutionCommand).filter(ExecutionCommand.id == req.command_id, ExecutionCommand.connector_device_id == device.id, ExecutionCommand.user_id == device.user_id).first()
    if not command:
        raise HTTPException(status_code=404, detail="Execution command not found for this connector.")
    if command.status in {"EXECUTED", "FAILED", "REJECTED", "EXPIRED", "CANCELLED", "RECONCILIATION_REQUIRED"}:
        return {"accepted": True, "status": command.status, "duplicate_report": True}
    if command.status != "CLAIMED":
        raise HTTPException(status_code=409, detail=f"Command is not claimed (status={command.status}).")
    payload = json.loads(command.payload_json)
    if req.outcome == "EXECUTED":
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
        existing = db.query(Trade).filter(Trade.proposal_id == proposal.id).first()
        if not existing:
            result = req.broker_result or {}
            fill_price = float(result.get("price") or proposal.entry_price)
            trade = Trade(
                user_id=device.user_id,
                mt5_account_id=device.mt5_account_id,
                proposal_id=proposal.id,
                ticket=req.broker_ticket,
                symbol=proposal.symbol,
                side=proposal.side,
                mode="mt5",
                volume=proposal.volume,
                entry_price=fill_price,
                stop_loss=proposal.stop_loss,
                take_profit=proposal.take_profit,
                status="OPEN",
            )
            db.add(trade)
        proposal.status = "EXECUTED"
        proposal.rejection_reason = None
    elif payload.get("proposal_id"):
        proposal = db.query(TradeProposal).filter(
            TradeProposal.id == payload["proposal_id"],
            TradeProposal.user_id == device.user_id,
        ).first()
        if proposal and proposal.status == "QUEUED":
            proposal.status = "FAILED"
            proposal.rejection_reason = req.message or "Connector could not execute the order."
    command.status = req.outcome
    command.result_json = json.dumps({"broker_ticket": req.broker_ticket, "message": req.message, "broker_result": req.broker_result})
    command.completed_at = utcnow()
    db.commit()
    realtime_bus.publish_sync(device.user_id, "execution_result", {"command_id": command.id, "status": command.status, "message": req.message})
    return {"accepted": True, "status": command.status}


@router.get("/status")
def connector_status(user: User = Depends(get_verified_user), db: Session = Depends(get_db)) -> dict:
    device = db.query(ConnectorDevice).filter(ConnectorDevice.user_id == user.id).order_by(ConnectorDevice.created_at.desc()).first()
    if not device:
        return {"connected": False, "status": "NOT_REGISTERED", "alert": "Install and register your Acebot Windows connector."}
    stale = not device.last_heartbeat_at or utcnow() - as_utc(device.last_heartbeat_at) > timedelta(seconds=60)
    if stale and device.status == "ONLINE":
        device.status = "OFFLINE"
        db.commit()
    return {"connected": device.status == "ONLINE" and not stale, "status": "OFFLINE" if stale else device.status, "last_heartbeat_at": device.last_heartbeat_at.isoformat() if device.last_heartbeat_at else None, "alert": "Acebot paused new trades because your MT5 connector is offline. Trading will resume after reconnection and fresh validation." if stale else None}
