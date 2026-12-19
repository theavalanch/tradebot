from __future__ import annotations

import platform
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.deps import get_admin_user
from app.core.database import get_db
from app.models.domain import AuditLog, MT5Account, TradingPermission, User
from app.services.audit import record_audit

router = APIRouter(prefix="/api/admin", tags=["admin"])


@router.get("/users")
def admin_list_users(admin: User = Depends(get_admin_user), db: Session = Depends(get_db)) -> dict:
    users = db.query(User).order_by(User.created_at.desc()).all()
    out = []
    for u in users:
        acc = db.query(MT5Account).filter(MT5Account.user_id == u.id).first()
        perm = db.query(TradingPermission).filter(TradingPermission.user_id == u.id).first()
        out.append(
            {
                "id": u.id,
                "email": u.email,
                "full_name": u.full_name,
                "role": u.role,
                "is_verified": u.is_verified,
                "is_suspended": u.is_suspended,
                "mt5_status": acc.connection_status if acc else "NONE",
                "mt5_leverage": acc.leverage if acc else None,
                "permission_mode": perm.mode if perm else "APPROVAL_MODE",
                "created_at": u.created_at.isoformat(),
            }
        )
    return {"users": out}


@router.post("/users/{user_id}/suspend")
def suspend_user(user_id: str, admin: User = Depends(get_admin_user), db: Session = Depends(get_db)) -> dict:
    target = db.query(User).filter(User.id == user_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found.")
    if target.id == admin.id:
        raise HTTPException(status_code=400, detail="Cannot suspend yourself.")
    target.is_suspended = True
    db.commit()
    record_audit(db, "USER_SUSPENDED", "user", user_id=target.id, actor_id=admin.id, resource_id=target.id)
    return {"suspended": True, "user_id": target.id}


@router.post("/users/{user_id}/activate")
def activate_user(user_id: str, admin: User = Depends(get_admin_user), db: Session = Depends(get_db)) -> dict:
    target = db.query(User).filter(User.id == user_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found.")
    target.is_suspended = False
    db.commit()
    record_audit(db, "USER_ACTIVATED", "user", user_id=target.id, actor_id=admin.id, resource_id=target.id)
    return {"suspended": False, "user_id": target.id}


@router.get("/audit-logs")
def admin_audit_logs(admin: User = Depends(get_admin_user), db: Session = Depends(get_db)) -> dict:
    logs = db.query(AuditLog).order_by(AuditLog.created_at.desc()).limit(100).all()
    return {
        "logs": [
            {
                "id": l.id,
                "user_id": l.user_id,
                "actor_id": l.actor_id,
                "action": l.action,
                "resource_type": l.resource_type,
                "ip_address": l.ip_address,
                "details": l.details_json,
                "created_at": l.created_at.isoformat(),
            }
            for l in logs
        ]
    }


@router.get("/health")
def admin_system_health(admin: User = Depends(get_admin_user), db: Session = Depends(get_db)) -> dict:
    total_users = db.query(User).count()
    connected_accounts = db.query(MT5Account).filter(MT5Account.connection_status == "CONNECTED").count()
    error_accounts = db.query(MT5Account).filter(MT5Account.connection_status == "ERROR").count()
    return {
        "platform": platform.system(),
        "python": platform.python_version(),
        "total_users": total_users,
        "connected_mt5_accounts": connected_accounts,
        "error_mt5_accounts": error_accounts,
    }
