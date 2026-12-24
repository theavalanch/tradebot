from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from app.api import admin, auth, connector, mt5_accounts, trading
from app.core.config import settings
from app.core.database import Base, SessionLocal, engine
from app.core.security import decode_access_token, hash_password
from app.models.domain import RiskSetting, TradingPermission, User
from app.services.redis_bus import realtime_bus
from app.services.trade_monitor import trade_monitor


def _bootstrap_admin() -> None:
    if not settings.admin_password:
        return
    db = SessionLocal()
    try:
        existing = db.query(User).filter(User.email == settings.admin_email.lower()).first()
        if not existing:
            u = User(
                email=settings.admin_email.lower(),
                full_name="Platform Administrator",
                password_hash=hash_password(settings.admin_password),
                role="admin",
                is_verified=True,
            )
            db.add(u)
            db.flush()
            db.add(TradingPermission(user_id=u.id, mode="VIEW_ONLY"))
            db.add(RiskSetting(user_id=u.id))
            db.commit()
    finally:
        db.close()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    Base.metadata.create_all(bind=engine)
    _bootstrap_admin()
    trade_monitor.start()
    try:
        yield
    finally:
        await trade_monitor.stop()


app = FastAPI(title="Acebot Trading Platform", version="1.0.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type", "Bypass-Tunnel-Reminder"],
)

app.include_router(auth.router)
app.include_router(mt5_accounts.router)
app.include_router(connector.router)
app.include_router(trading.router)
app.include_router(admin.router)


@app.get("/api/health")
def health() -> dict:
    return {"ok": True, "service": "acebot-trading-platform"}


@app.websocket("/ws/{token}")
async def websocket_endpoint(websocket: WebSocket, token: str) -> None:
    try:
        payload = decode_access_token(token)
        user_id = str(payload.get("sub") or "")
        if not user_id:
            await websocket.close(code=1008)
            return
    except ValueError:
        await websocket.close(code=1008)
        return

    await realtime_bus.connect(user_id, websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        realtime_bus.disconnect(user_id, websocket)
