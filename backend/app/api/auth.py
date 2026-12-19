from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import enforce_rate_limit, get_current_user
from app.core.database import get_db
from app.core.security import create_access_token, hash_password, verify_password
from app.models.domain import AuditLog, RiskSetting, TradingPermission, User
from app.services.audit import record_audit

router = APIRouter(prefix="/api/auth", tags=["auth"], dependencies=[Depends(enforce_rate_limit)])


class RegisterRequest(BaseModel):
    email: str = Field(min_length=5, max_length=255)
    full_name: str = Field(min_length=2, max_length=120)
    password: str = Field(min_length=8, max_length=128)


class LoginRequest(BaseModel):
    email: str
    password: str


class VerifyEmailRequest(BaseModel):
    token: str


class ForgotPasswordRequest(BaseModel):
    email: str


class ResetPasswordRequest(BaseModel):
    token: str
    new_password: str = Field(min_length=8, max_length=128)


class UpdateProfileRequest(BaseModel):
    full_name: str = Field(min_length=2, max_length=120)


@router.post("/register", status_code=status.HTTP_201_CREATED)
def register(req: RegisterRequest, request: Request, db: Session = Depends(get_db)) -> dict:
    email = req.email.strip().lower()
    if "@" not in email or "." not in email.split("@")[-1]:
        raise HTTPException(status_code=400, detail="Valid email address required.")
    if db.query(User).filter(User.email == email).first():
        raise HTTPException(status_code=409, detail="An account with this email already exists.")

    verify_token = secrets.token_urlsafe(24)
    user = User(
        email=email,
        full_name=req.full_name.strip(),
        password_hash=hash_password(req.password),
        role="user",
        is_verified=False,
        verification_token=verify_token,
    )
    db.add(user)
    db.flush()

    db.add(TradingPermission(user_id=user.id, mode="APPROVAL_MODE"))
    db.add(RiskSetting(user_id=user.id))
    db.commit()
    db.refresh(user)

    ip = request.client.host if request.client else None
    record_audit(db, "USER_REGISTERED", "user", user_id=user.id, resource_id=user.id, ip_address=ip)
    return {
        "user_id": user.id,
        "email": user.email,
        "full_name": user.full_name,
        "is_verified": user.is_verified,
        "verification_token": verify_token,  # Returned in dev/API so email flow can be completed without SMTP
        "message": "Registration successful. Verify your email to unlock trading connections.",
    }


@router.post("/verify-email")
def verify_email(req: VerifyEmailRequest, request: Request, db: Session = Depends(get_db)) -> dict:
    user = db.query(User).filter(User.verification_token == req.token).first()
    if not user:
        raise HTTPException(status_code=400, detail="Invalid verification token.")
    user.is_verified = True
    user.verification_token = None
    db.commit()
    ip = request.client.host if request.client else None
    record_audit(db, "EMAIL_VERIFIED", "user", user_id=user.id, resource_id=user.id, ip_address=ip)
    return {"verified": True, "email": user.email}


@router.post("/login")
def login(req: LoginRequest, request: Request, db: Session = Depends(get_db)) -> dict:
    email = req.email.strip().lower()
    user = db.query(User).filter(User.email == email).first()
    ip = request.client.host if request.client else None
    if not user or not verify_password(req.password, user.password_hash):
        record_audit(db, "LOGIN_FAILED", "auth", ip_address=ip, details={"email": email})
        raise HTTPException(status_code=401, detail="Invalid email or password.")
    if user.is_suspended:
        raise HTTPException(status_code=403, detail="Account suspended by administrator.")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="Account is inactive.")

    token = create_access_token(subject=user.id, role=user.role)
    record_audit(db, "USER_LOGIN", "auth", user_id=user.id, resource_id=user.id, ip_address=ip)
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": {
            "id": user.id,
            "email": user.email,
            "full_name": user.full_name,
            "role": user.role,
            "is_verified": user.is_verified,
        },
    }


@router.post("/forgot-password")
def forgot_password(req: ForgotPasswordRequest, db: Session = Depends(get_db)) -> dict:
    email = req.email.strip().lower()
    user = db.query(User).filter(User.email == email).first()
    if not user:
        return {"message": "If the email exists, a password reset token has been issued."}
    token = secrets.token_urlsafe(24)
    user.reset_token = token
    user.reset_token_expires_at = datetime.now(timezone.utc) + timedelta(minutes=30)
    db.commit()
    record_audit(db, "PASSWORD_RESET_REQUESTED", "user", user_id=user.id, resource_id=user.id)
    return {"message": "Password reset token issued.", "reset_token": token}


@router.post("/reset-password")
def reset_password(req: ResetPasswordRequest, db: Session = Depends(get_db)) -> dict:
    user = db.query(User).filter(User.reset_token == req.token).first()
    if not user or not user.reset_token_expires_at:
        raise HTTPException(status_code=400, detail="Invalid or expired reset token.")
    exp = user.reset_token_expires_at
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)
    if exp < datetime.now(timezone.utc):
        raise HTTPException(status_code=400, detail="Reset token has expired.")
    user.password_hash = hash_password(req.new_password)
    user.reset_token = None
    user.reset_token_expires_at = None
    db.commit()
    record_audit(db, "PASSWORD_RESET_COMPLETED", "user", user_id=user.id, resource_id=user.id)
    return {"reset": True}


@router.get("/me")
def me(user: User = Depends(get_current_user)) -> dict:
    return {
        "id": user.id,
        "email": user.email,
        "full_name": user.full_name,
        "role": user.role,
        "is_verified": user.is_verified,
        "created_at": user.created_at.isoformat(),
    }


@router.patch("/profile")
def update_profile(req: UpdateProfileRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    user.full_name = req.full_name.strip()
    db.commit()
    record_audit(db, "PROFILE_UPDATED", "user", user_id=user.id, resource_id=user.id)
    return {"id": user.id, "full_name": user.full_name, "email": user.email}


@router.get("/activity")
def my_activity(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    logs = (
        db.query(AuditLog)
        .filter(AuditLog.user_id == user.id)
        .order_by(AuditLog.created_at.desc())
        .limit(50)
        .all()
    )
    return {
        "activity": [
            {
                "id": l.id,
                "action": l.action,
                "resource_type": l.resource_type,
                "resource_id": l.resource_id,
                "ip_address": l.ip_address,
                "created_at": l.created_at.isoformat(),
            }
            for l in logs
        ]
    }
