from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import enforce_rate_limit, get_verified_user
from app.core.database import get_db
from app.core.security import decrypt_secret, encrypt_secret
from app.models.domain import MT5Account, TradingPermission, User
from app.services.audit import record_audit
from app.services.mt5_worker import MT5WorkerClient, MT5WorkerUnavailable
from app.services.redis_bus import realtime_bus
from app.services.trade_monitor import trade_monitor

router = APIRouter(prefix="/api/mt5", tags=["mt5"], dependencies=[Depends(enforce_rate_limit)])


class ConnectMT5Request(BaseModel):
    label: str = Field(default="Primary MT5", max_length=80)
    login: str = Field(min_length=3, max_length=64)
    server: str = Field(min_length=2, max_length=120)
    password: str = Field(min_length=1, max_length=256)
    account_mode: str = Field(default="demo", pattern="^(demo|live)$")


class ModifyPositionRequest(BaseModel):
    stop_loss: float = Field(gt=0)
    take_profit: float | None = Field(default=None, gt=0)


class RegisterLocalMT5Request(BaseModel):
    label: str = Field(default="Primary MT5", max_length=80)
    login: str = Field(min_length=3, max_length=64)
    server: str = Field(min_length=2, max_length=120)
    account_mode: str = Field(default="demo", pattern="^(demo|live)$")


def _serialize_account(acc: MT5Account) -> dict:
    return {
        "id": acc.id,
        "label": acc.label,
        "login": acc.login,
        "server": acc.server,
        "connection_status": acc.connection_status,
        "account_mode": acc.account_mode,
        "currency": acc.currency,
        "leverage": acc.leverage,
        "balance": acc.balance,
        "equity": acc.equity,
        "margin_used": acc.margin_used,
        "margin_free": acc.margin_free,
        "last_heartbeat_at": acc.last_heartbeat_at.isoformat() if acc.last_heartbeat_at else None,
        "last_error": acc.last_error,
        "created_at": acc.created_at.isoformat(),
    }


@router.get("/account")
def get_my_mt5_account(user: User = Depends(get_verified_user), db: Session = Depends(get_db)) -> dict:
    acc = db.query(MT5Account).filter(MT5Account.user_id == user.id).order_by(MT5Account.created_at.desc()).first()
    if not acc:
        return {"connected": False, "account": None}
    return {"connected": acc.connection_status == "CONNECTED", "account": _serialize_account(acc)}


@router.post("/connect")
def connect_mt5(
    req: ConnectMT5Request,
    request: Request,
    user: User = Depends(get_verified_user),
    db: Session = Depends(get_db),
) -> dict:
    acc = db.query(MT5Account).filter(MT5Account.user_id == user.id).first()
    enc_pw = encrypt_secret(req.password)
    if acc is None:
        acc = MT5Account(
            user_id=user.id,
            label=req.label.strip(),
            login=req.login.strip(),
            server=req.server.strip(),
            encrypted_password=enc_pw,
            account_mode=req.account_mode,
        )
        db.add(acc)
        db.flush()
    else:
        acc.label = req.label.strip()
        acc.login = req.login.strip()
        acc.server = req.server.strip()
        acc.encrypted_password = enc_pw
        acc.account_mode = req.account_mode

    try:
        worker = MT5WorkerClient(acc.id, acc.login, acc.server, req.password)
        snap = worker.verify_and_snapshot()
        acc.connection_status = "CONNECTED" if snap["connected"] else "ERROR"
        acc.account_mode = snap["account_mode"]
        acc.currency = snap["currency"]
        acc.leverage = snap["leverage"]
        acc.balance = snap["balance"]
        acc.equity = snap["equity"]
        acc.margin_used = snap["margin_used"]
        acc.margin_free = snap["margin_free"]
        acc.last_heartbeat_at = datetime.now(timezone.utc)
        acc.last_error = None
    except MT5WorkerUnavailable as exc:
        acc.connection_status = "ERROR"
        acc.last_error = str(exc)

    db.commit()
    db.refresh(acc)
    ip = request.client.host if request.client else None
    record_audit(db, "MT5_CONNECT_ATTEMPT", "mt5_account", user_id=user.id, resource_id=acc.id, ip_address=ip, details={"status": acc.connection_status})
    realtime_bus.publish_sync(user.id, "mt5_status", _serialize_account(acc))
    return {"account": _serialize_account(acc)}


@router.post("/register-local")
def register_local_mt5(
    req: RegisterLocalMT5Request,
    request: Request,
    user: User = Depends(get_verified_user),
    db: Session = Depends(get_db),
) -> dict:
    """Register account identity only; broker credentials stay in the user's local MT5 terminal."""
    acc = db.query(MT5Account).filter(MT5Account.user_id == user.id).first()
    local_marker = encrypt_secret("MANAGED_BY_LOCAL_ACEBOT_CONNECTOR")
    if acc is None:
        acc = MT5Account(
            user_id=user.id,
            label=req.label.strip(),
            login=req.login.strip(),
            server=req.server.strip(),
            encrypted_password=local_marker,
            account_mode=req.account_mode,
            connection_status="DISCONNECTED",
        )
        db.add(acc)
    else:
        acc.label = req.label.strip()
        acc.login = req.login.strip()
        acc.server = req.server.strip()
        acc.encrypted_password = local_marker
        acc.account_mode = req.account_mode
        acc.connection_status = "DISCONNECTED"
        acc.last_error = "Waiting for the local Acebot connector."
    db.commit()
    db.refresh(acc)
    ip = request.client.host if request.client else None
    record_audit(db, "MT5_LOCAL_ACCOUNT_REGISTERED", "mt5_account", user_id=user.id, resource_id=acc.id, ip_address=ip)
    return {"account": _serialize_account(acc), "next_step": "Register a Windows connector for this account and sign in to MT5 locally."}


@router.post("/disconnect")
def disconnect_mt5(
    request: Request,
    user: User = Depends(get_verified_user),
    db: Session = Depends(get_db),
) -> dict:
    acc = db.query(MT5Account).filter(MT5Account.user_id == user.id).first()
    if not acc:
        raise HTTPException(status_code=404, detail="No MT5 account connected.")
    acc.connection_status = "DISCONNECTED"
    acc.last_error = "Disconnected by user"
    perm = db.query(TradingPermission).filter(TradingPermission.user_id == user.id).first()
    if perm:
        perm.mode = "DISCONNECTED"
    db.commit()
    ip = request.client.host if request.client else None
    record_audit(db, "MT5_DISCONNECTED", "mt5_account", user_id=user.id, resource_id=acc.id, ip_address=ip)
    realtime_bus.publish_sync(user.id, "mt5_status", _serialize_account(acc))
    return {"disconnected": True, "account": _serialize_account(acc)}


@router.post("/sync")
def sync_mt5(user: User = Depends(get_verified_user), db: Session = Depends(get_db)) -> dict:
    acc = db.query(MT5Account).filter(MT5Account.user_id == user.id).first()
    if not acc:
        raise HTTPException(status_code=404, detail="No MT5 account configured.")
    pw = decrypt_secret(acc.encrypted_password)
    try:
        worker = MT5WorkerClient(acc.id, acc.login, acc.server, pw)
        snap = worker.verify_and_snapshot()
        acc.connection_status = "CONNECTED" if snap["connected"] else "ERROR"
        acc.account_mode = snap["account_mode"]
        acc.currency = snap["currency"]
        acc.leverage = snap["leverage"]
        acc.balance = snap["balance"]
        acc.equity = snap["equity"]
        acc.margin_used = snap["margin_used"]
        acc.margin_free = snap["margin_free"]
        acc.last_heartbeat_at = datetime.now(timezone.utc)
        acc.last_error = None
        db.commit()
        positions = worker.open_positions()
        return {"account": _serialize_account(acc), "open_positions": positions}
    except MT5WorkerUnavailable as exc:
        acc.connection_status = "ERROR"
        acc.last_error = str(exc)
        db.commit()
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/positions")
def get_positions(user: User = Depends(get_verified_user), db: Session = Depends(get_db)) -> dict:
    acc = db.query(MT5Account).filter(MT5Account.user_id == user.id).first()
    if not acc or acc.connection_status != "CONNECTED":
        return {"open_positions": [], "historical_deals": []}
    pw = decrypt_secret(acc.encrypted_password)
    try:
        worker = MT5WorkerClient(acc.id, acc.login, acc.server, pw)
        return {"open_positions": worker.open_positions(), "historical_deals": worker.historical_deals()}
    except MT5WorkerUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/positions/{ticket}/modify")
def modify_position(
    ticket: int,
    req: ModifyPositionRequest,
    user: User = Depends(get_verified_user),
    db: Session = Depends(get_db),
) -> dict:
    acc = db.query(MT5Account).filter(MT5Account.user_id == user.id).first()
    if not acc or acc.connection_status != "CONNECTED":
        raise HTTPException(status_code=400, detail="MT5 account is not connected.")
    pw = decrypt_secret(acc.encrypted_password)
    try:
        worker = MT5WorkerClient(acc.id, acc.login, acc.server, pw)
        res = worker.modify_sl_tp(ticket, req.stop_loss, req.take_profit)
        record_audit(db, "POSITION_MODIFIED", "mt5_position", user_id=user.id, resource_id=str(ticket), details=res)
        return res
    except MT5WorkerUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/positions/{ticket}/close")
def close_position(
    ticket: int,
    user: User = Depends(get_verified_user),
    db: Session = Depends(get_db),
) -> dict:
    acc = db.query(MT5Account).filter(MT5Account.user_id == user.id).first()
    if not acc or acc.connection_status != "CONNECTED":
        raise HTTPException(status_code=400, detail="MT5 account is not connected.")
    pw = decrypt_secret(acc.encrypted_password)
    try:
        worker = MT5WorkerClient(acc.id, acc.login, acc.server, pw)
        res = worker.close_position(ticket)
        record_audit(db, "POSITION_CLOSED", "mt5_position", user_id=user.id, resource_id=str(ticket), details=res)
        return res
    except MT5WorkerUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/monitor")
def run_monitor_now(user: User = Depends(get_verified_user), db: Session = Depends(get_db)) -> dict:
    actions = trade_monitor.monitor_user_trades(db, user.id)
    return {"actions": actions}
