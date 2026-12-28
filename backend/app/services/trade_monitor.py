from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.core.security import decrypt_secret
from app.engine.ai_engine import generate_multi_asset_signal
from app.models.domain import MT5Account, Trade, TradingPermission
from app.services.audit import record_audit
from app.services.mt5_worker import MT5WorkerClient, MT5WorkerUnavailable
from app.services.redis_bus import realtime_bus

logger = logging.getLogger(__name__)


class TradeMonitorService:
    """
    Background monitor for active MT5 trades:
    1. Syncs trades closed by broker SL/TP.
    2. Moves SL to break-even when profit >= 1.0R.
    3. Auto-closes open positions if a strong opposite AI reversal signal appears.
    """

    def __init__(self, interval_seconds: int = 45) -> None:
        self.interval_seconds = interval_seconds
        self._task: asyncio.Task | None = None
        self._running = False

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._running = True
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        self._running = False
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def _loop(self) -> None:
        while self._running:
            try:
                await asyncio.to_thread(self.monitor_all_users)
            except Exception as exc:
                logger.warning("Trade monitor cycle error: %s", exc)
            await asyncio.sleep(self.interval_seconds)

    def monitor_all_users(self) -> list[dict[str, Any]]:
        db = SessionLocal()
        actions: list[dict[str, Any]] = []
        try:
            open_trades = (
                db.query(Trade)
                .filter(Trade.status == "OPEN", Trade.mode.in_(("mt5", "live")), Trade.ticket.isnot(None))
                .all()
            )
            by_user: dict[str, list[Trade]] = {}
            for t in open_trades:
                by_user.setdefault(t.user_id, []).append(t)

            for user_id, trades in by_user.items():
                actions.extend(self.monitor_user_trades(db, user_id, trades))
        finally:
            db.close()
        return actions

    def monitor_user_trades(self, db: Session, user_id: str, trades: list[Trade] | None = None) -> list[dict[str, Any]]:
        perm = db.query(TradingPermission).filter(TradingPermission.user_id == user_id).first()
        if perm and perm.mode == "DISCONNECTED":
            return []

        acc = db.query(MT5Account).filter(MT5Account.user_id == user_id, MT5Account.connection_status == "CONNECTED").first()
        if not acc:
            return []
        # Connector-managed accounts are monitored by the local Windows agent;
        # this cloud process must never instantiate the Windows MT5 integration.
        local_connector = db.query(ConnectorDevice.id).filter(
            ConnectorDevice.user_id == user_id,
            ConnectorDevice.mt5_account_id == acc.id,
        ).first()
        if local_connector:
            return []

        if trades is None:
            trades = (
                db.query(Trade)
                .filter(Trade.user_id == user_id, Trade.status == "OPEN", Trade.mode.in_(("mt5", "live")), Trade.ticket.isnot(None))
                .all()
            )
        if not trades:
            return []

        pw = decrypt_secret(acc.encrypted_password)
        worker = MT5WorkerClient(acc.id, acc.login, acc.server, pw)
        actions: list[dict[str, Any]] = []

        try:
            live_positions = {int(p["ticket"]): p for p in worker.open_positions()}
            deals = worker.historical_deals(days=7)
        except MT5WorkerUnavailable:
            return []

        for t in trades:
            ticket = int(t.ticket) if t.ticket is not None else None
            if ticket is None:
                continue

            # 1. Sync if closed externally by broker SL/TP
            if ticket not in live_positions:
                matched = next((d for d in deals if int(d["ticket"]) == ticket), None)
                t.status = "CLOSED"
                t.closed_at = datetime.now(timezone.utc)
                if matched:
                    t.exit_price = float(matched["price"])
                    t.pnl = float(matched["profit"]) + float(matched["commission"]) + float(matched["swap"])
                db.commit()
                actions.append({"ticket": ticket, "symbol": t.symbol, "action": "SYNCED_CLOSED", "pnl": t.pnl})
                realtime_bus.publish_sync(user_id, "trade_closed", {"ticket": ticket, "symbol": t.symbol, "pnl": t.pnl})
                continue

            pos = live_positions[ticket]
            if perm and perm.mode not in ("AUTO_TRADE", "PAUSE_TRADING"):
                continue

            # 2. Break-even protection at >= 1.0R
            risk_dist = abs(float(t.entry_price) - float(t.stop_loss))
            if risk_dist > 0:
                try:
                    spec = worker.symbol_spec(t.symbol)
                    cur_px = float(spec["bid"] if t.side == "buy" else spec["ask"])
                    favorable = (cur_px - t.entry_price) if t.side == "buy" else (t.entry_price - cur_px)
                    sl_not_be = (t.side == "buy" and float(pos["sl"]) < t.entry_price) or (
                        t.side == "sell" and float(pos["sl"]) > t.entry_price
                    )
                    if favorable >= risk_dist and sl_not_be:
                        worker.modify_sl_tp(ticket, t.entry_price, t.take_profit)
                        t.stop_loss = t.entry_price
                        db.commit()
                        actions.append({"ticket": ticket, "symbol": t.symbol, "action": "MOVED_TO_BREAKEVEN"})
                except MT5WorkerUnavailable:
                    pass

            # 3. AI reversal auto-close check
            try:
                bars = worker.rates(t.symbol, "H1", count=180)
                sig = generate_multi_asset_signal(t.symbol, {"H1": bars}, primary_tf="H1")
                opp_dir = "SELL" if t.side == "buy" else "BUY"
                if sig["direction"] == opp_dir and sig["calibrated_probability"] >= 0.65:
                    closed = worker.close_position(ticket)
                    t.status = "CLOSED"
                    t.exit_price = float(closed["closed_price"])
                    t.pnl = float(pos["profit"])
                    t.closed_at = datetime.now(timezone.utc)
                    db.commit()
                    record_audit(
                        db,
                        "AI_AUTO_CLOSED_TRADE",
                        "trade",
                        user_id=user_id,
                        resource_id=t.id,
                        details={"ticket": ticket, "reason": sig["advice"]},
                    )
                    actions.append({"ticket": ticket, "symbol": t.symbol, "action": "AI_AUTO_CLOSED", "pnl": t.pnl})
                    realtime_bus.publish_sync(user_id, "trade_closed", {"ticket": ticket, "symbol": t.symbol, "pnl": t.pnl})
            except Exception:
                pass

        return actions


trade_monitor = TradeMonitorService()
