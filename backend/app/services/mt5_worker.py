from __future__ import annotations

import os
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from app.core.config import settings


class MT5WorkerUnavailable(RuntimeError):
    pass


def pip_size(symbol: str) -> float:
    clean = symbol.upper()
    if "JPY" in clean:
        return 0.01
    if clean.startswith(("XAU", "XAG")):
        return 0.01
    if clean.startswith(("BTC", "ETH")):
        return 1.0
    return 0.0001


class MT5WorkerClient:
    """
    Isolated per-account MetaTrader 5 terminal worker.
    Uses Windows MT5 Python IPC with encrypted credentials decrypted only in-memory for the call.
    """

    _lock = threading.RLock()

    def __init__(self, account_id: str, login: str, server: str, password: str) -> None:
        self.account_id = account_id
        self.login = login
        self.server = server
        self.password = password
        try:
            import MetaTrader5 as mt5
        except ImportError as exc:
            raise MT5WorkerUnavailable(
                "MetaTrader5 Python package is only available on Windows VPS execution nodes."
            ) from exc
        self.mt5 = mt5

    def _terminal_path(self) -> str | None:
        custom = Path(settings.mt5_instances_dir) / self.account_id / "terminal64.exe"
        if custom.exists():
            return str(custom)
        env_path = os.getenv("MT5_PATH")
        return env_path or None

    def _connect(self) -> None:
        mt5 = self.mt5
        path = self._terminal_path()
        kwargs: dict[str, Any] = {
            "login": int(self.login),
            "password": self.password,
            "server": self.server,
        }
        if path:
            kwargs["path"] = path
            kwargs["portable"] = True
        ok = mt5.initialize(**kwargs)
        if not ok:
            err = mt5.last_error()
            # If the running MT5 terminal is already logged into this exact login, allow reading its session
            if mt5.initialize(path) if path else mt5.initialize():
                acc = mt5.account_info()
                if acc is not None and str(acc.login) == str(self.login):
                    return
                mt5.shutdown()
            raise MT5WorkerUnavailable(
                f"MT5 terminal initialization failed: {err}. Verify your MT5 Login, Master/Trading Password (not Investor password), and exact Broker Server name."
            )

    def _shutdown(self) -> None:
        self.mt5.shutdown()

    def _resolve_symbol(self, canonical_symbol: str) -> str:
        mt5 = self.mt5
        clean = canonical_symbol.strip().upper()
        if mt5.symbol_select(clean, True):
            return clean
        all_syms = mt5.symbols_get()
        if all_syms:
            for s in all_syms:
                if s.name.upper().startswith(clean) and len(s.name) <= len(clean) + 6:
                    if mt5.symbol_select(s.name, True):
                        return s.name
        raise MT5WorkerUnavailable(f"Instrument {canonical_symbol} not available on broker {self.server}.")

    def verify_and_snapshot(self) -> dict[str, Any]:
        with self._lock:
            self._connect()
            try:
                acc = self.mt5.account_info()
                term = self.mt5.terminal_info()
                if acc is None:
                    raise MT5WorkerUnavailable("Could not read MT5 account_info after login.")
                return {
                    "connected": bool(term and term.connected),
                    "trade_allowed": bool(term and term.trade_allowed),
                    "account_mode": "demo" if acc.trade_mode == self.mt5.ACCOUNT_TRADE_MODE_DEMO else "live",
                    "currency": str(acc.currency or "USD"),
                    "leverage": int(acc.leverage or 100),
                    "balance": float(acc.balance),
                    "equity": float(acc.equity),
                    "margin_used": float(acc.margin),
                    "margin_free": float(acc.margin_free),
                }
            finally:
                self._shutdown()

    def supported_instruments(self) -> list[str]:
        with self._lock:
            self._connect()
            try:
                syms = self.mt5.symbols_get()
                return [s.name for s in syms[:100]] if syms else []
            finally:
                self._shutdown()

    def symbol_spec(self, symbol: str) -> dict[str, Any]:
        with self._lock:
            self._connect()
            try:
                broker_sym = self._resolve_symbol(symbol)
                info = self.mt5.symbol_info(broker_sym)
                tick = self.mt5.symbol_info_tick(broker_sym)
                if info is None or tick is None:
                    raise MT5WorkerUnavailable(f"No quote/spec for {symbol}.")
                p_size = pip_size(symbol)
                spread_pips = float(tick.ask - tick.bid) / p_size if p_size > 0 else 0.0
                return {
                    "symbol": symbol.upper(),
                    "broker_symbol": broker_sym,
                    "bid": float(tick.bid),
                    "ask": float(tick.ask),
                    "spread_pips": round(spread_pips, 2),
                    "digits": int(info.digits),
                    "point": float(info.point),
                    "volume_min": float(info.volume_min or 0.01),
                    "volume_max": float(info.volume_max or 100.0),
                    "volume_step": float(info.volume_step or 0.01),
                    "contract_size": float(info.trade_contract_size or 100_000.0),
                    "tick_value": float(info.trade_tick_value or 1.0),
                    "tick_size": float(info.trade_tick_size or info.point or 0.00001),
                    "stops_level": int(info.trade_stops_level or 0),
                }
            finally:
                self._shutdown()

    def rates(self, symbol: str, timeframe: str, count: int = 250) -> list[dict[str, Any]]:
        mt5 = self.mt5
        tf_map = {
            "M5": mt5.TIMEFRAME_M5,
            "M15": mt5.TIMEFRAME_M15,
            "M30": mt5.TIMEFRAME_M30,
            "H1": mt5.TIMEFRAME_H1,
            "H4": mt5.TIMEFRAME_H4,
            "D1": mt5.TIMEFRAME_D1,
        }
        tf = timeframe.upper()
        if tf not in tf_map:
            raise ValueError(f"Unsupported timeframe: {timeframe}")
        with self._lock:
            self._connect()
            try:
                broker_sym = self._resolve_symbol(symbol)
                raw = mt5.copy_rates_from_pos(broker_sym, tf_map[tf], 0, count)
                if raw is None or len(raw) == 0:
                    raise MT5WorkerUnavailable(f"No rates returned for {symbol} ({tf}).")
                return [
                    {
                        "time": datetime.fromtimestamp(int(r["time"]), timezone.utc).isoformat(),
                        "open": float(r["open"]),
                        "high": float(r["high"]),
                        "low": float(r["low"]),
                        "close": float(r["close"]),
                        "tick_volume": int(r["tick_volume"]),
                    }
                    for r in raw
                ]
            finally:
                self._shutdown()

    def open_positions(self) -> list[dict[str, Any]]:
        mt5 = self.mt5
        with self._lock:
            self._connect()
            try:
                pos = mt5.positions_get()
                if not pos:
                    return []
                return [
                    {
                        "ticket": int(p.ticket),
                        "symbol": str(p.symbol),
                        "side": "buy" if p.type == mt5.POSITION_TYPE_BUY else "sell",
                        "volume": float(p.volume),
                        "price_open": float(p.price_open),
                        "sl": float(p.sl),
                        "tp": float(p.tp),
                        "profit": float(p.profit),
                        "swap": float(p.swap),
                    }
                    for p in pos
                ]
            finally:
                self._shutdown()

    def historical_deals(self, days: int = 30) -> list[dict[str, Any]]:
        mt5 = self.mt5
        with self._lock:
            self._connect()
            try:
                end = datetime.now(timezone.utc)
                start = end - timedelta(days=days)
                deals = mt5.history_deals_get(start, end)
                if not deals:
                    return []
                return [
                    {
                        "ticket": int(d.ticket),
                        "symbol": str(d.symbol),
                        "volume": float(d.volume),
                        "price": float(d.price),
                        "profit": float(d.profit),
                        "commission": float(d.commission),
                        "swap": float(d.swap),
                        "time": datetime.fromtimestamp(int(d.time), timezone.utc).isoformat(),
                    }
                    for d in deals
                    if d.entry == mt5.DEAL_ENTRY_OUT
                ]
            finally:
                self._shutdown()

    def place_order(self, symbol: str, side: str, volume: float, sl: float, tp: float | None) -> dict[str, Any]:
        mt5 = self.mt5
        with self._lock:
            self._connect()
            try:
                broker_sym = self._resolve_symbol(symbol)
                info = mt5.symbol_info(broker_sym)
                tick = mt5.symbol_info_tick(broker_sym)
                term = mt5.terminal_info()
                if term is not None and not term.trade_allowed:
                    raise MT5WorkerUnavailable(
                        "AutoTrading is disabled in your MetaTrader 5 terminal. Open MT5 and click the 'Algo Trading' button on the top toolbar so it turns green."
                    )
                if info is None or tick is None:
                    raise MT5WorkerUnavailable(f"No live quote for {symbol}.")
                price = float(tick.ask if side == "buy" else tick.bid)
                digits = int(info.digits)
                filling = mt5.ORDER_FILLING_FOK if (info.filling_mode & 1) else (mt5.ORDER_FILLING_IOC if (info.filling_mode & 2) else mt5.ORDER_FILLING_RETURN)
                req = {
                    "action": mt5.TRADE_ACTION_DEAL,
                    "symbol": broker_sym,
                    "volume": round(float(volume), 2),
                    "type": mt5.ORDER_TYPE_BUY if side == "buy" else mt5.ORDER_TYPE_SELL,
                    "price": round(price, digits),
                    "sl": round(float(sl), digits),
                    "tp": round(float(tp), digits) if tp else 0.0,
                    "deviation": 20,
                    "magic": 884422,
                    "comment": "Acebot SaaS",
                    "type_time": mt5.ORDER_TIME_GTC,
                    "type_filling": filling,
                }
                res = mt5.order_send(req)
                if res is None or res.retcode != mt5.TRADE_RETCODE_DONE:
                    raise MT5WorkerUnavailable(f"MT5 order rejected: {getattr(res, 'comment', mt5.last_error())}")
                return {"ticket": int(res.order), "price": float(res.price), "volume": float(res.volume)}
            finally:
                self._shutdown()

    def modify_sl_tp(self, ticket: int, sl: float, tp: float | None) -> dict[str, Any]:
        mt5 = self.mt5
        with self._lock:
            self._connect()
            try:
                req = {
                    "action": mt5.TRADE_ACTION_SLTP,
                    "position": int(ticket),
                    "sl": float(sl),
                    "tp": float(tp) if tp else 0.0,
                }
                res = mt5.order_send(req)
                if res is None or res.retcode != mt5.TRADE_RETCODE_DONE:
                    raise MT5WorkerUnavailable(f"Modify SL/TP failed: {getattr(res, 'comment', mt5.last_error())}")
                return {"ticket": ticket, "sl": sl, "tp": tp}
            finally:
                self._shutdown()

    def close_position(self, ticket: int) -> dict[str, Any]:
        mt5 = self.mt5
        with self._lock:
            self._connect()
            try:
                pos_list = mt5.positions_get(ticket=int(ticket))
                if not pos_list:
                    raise MT5WorkerUnavailable(f"Position {ticket} not found.")
                p = pos_list[0]
                tick = mt5.symbol_info_tick(p.symbol)
                is_buy = p.type == mt5.POSITION_TYPE_BUY
                req = {
                    "action": mt5.TRADE_ACTION_DEAL,
                    "position": int(ticket),
                    "symbol": p.symbol,
                    "volume": float(p.volume),
                    "type": mt5.ORDER_TYPE_SELL if is_buy else mt5.ORDER_TYPE_BUY,
                    "price": float(tick.bid if is_buy else tick.ask),
                    "deviation": 20,
                    "magic": 884422,
                    "comment": "Acebot Close",
                    "type_time": mt5.ORDER_TIME_GTC,
                    "type_filling": mt5.ORDER_FILLING_IOC,
                }
                res = mt5.order_send(req)
                if res is None or res.retcode != mt5.TRADE_RETCODE_DONE:
                    raise MT5WorkerUnavailable(f"Close failed: {getattr(res, 'comment', mt5.last_error())}")
                return {"ticket": ticket, "closed_price": float(res.price)}
            finally:
                self._shutdown()
