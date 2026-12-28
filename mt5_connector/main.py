"""Acebot Windows MT5 connector.

Order execution is opt-in, demo-account-only, and performed locally by the
Windows terminal. A command is never automatically replayed after an uncertain
broker response; it is reconciled against broker positions/deals first.
"""
from __future__ import annotations

import asyncio
import os
import platform
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from dotenv import load_dotenv

load_dotenv()
API_URL = os.environ.get("ACEBOT_API_URL", "").rstrip("/")
TOKEN = os.environ.get("ACEBOT_CONNECTOR_TOKEN", "")
POLL_SECONDS = max(2, int(os.environ.get("ACEBOT_POLL_SECONDS", "5")))
HEARTBEAT_SECONDS = max(5, int(os.environ.get("ACEBOT_HEARTBEAT_SECONDS", "15")))
EXECUTION_ENABLED = os.environ.get("ACEBOT_ENABLE_ORDER_EXECUTION", "false").lower() == "true"
SYMBOLS = [
    s.strip().upper()
    for s in os.environ.get(
        "ACEBOT_SYMBOLS",
        "EURUSD,GBPUSD,USDJPY,AUDUSD,NZDUSD,USDCAD,USDCHF,EURJPY,GBPJPY,EURGBP,XAUUSD,XAGUSD,BTCUSD,ETHUSD",
    ).split(",")
    if s.strip()
]


def _pip_size(symbol: str) -> float:
    clean = symbol.upper()
    if "JPY" in clean or clean.startswith(("XAU", "XAG")):
        return 0.01
    if clean.startswith(("BTC", "ETH")):
        return 1.0
    return 0.0001


class MT5Terminal:
    def __init__(self, mt5_module: Any = None) -> None:
        if mt5_module is not None:
            self.mt5 = mt5_module
            return
        if platform.system() != "Windows":
            raise RuntimeError("The official MetaTrader5 Python integration requires Windows.")
        try:
            import MetaTrader5 as mt5
        except ImportError as exc:
            raise RuntimeError("Install the MetaTrader5 package on the Windows computer running MT5.") from exc
        self.mt5 = mt5

    def _collect_positions(self) -> list[dict[str, Any]]:
        pos = self.mt5.positions_get() or []
        return [
            {
                "ticket": int(p.ticket),
                "symbol": str(p.symbol),
                "side": "buy" if int(p.type) == int(self.mt5.POSITION_TYPE_BUY) else "sell",
                "volume": float(p.volume),
                "price_open": float(p.price_open),
                "sl": float(p.sl),
                "tp": float(p.tp),
                "profit": float(p.profit),
                "swap": float(getattr(p, "swap", 0.0)),
                "comment": str(getattr(p, "comment", "")),
            }
            for p in pos
        ]

    def _collect_deals(self, days: int = 14) -> list[dict[str, Any]]:
        end = datetime.now(timezone.utc)
        start = end - timedelta(days=days)
        deals = self.mt5.history_deals_get(start, end) or []
        out = []
        for d in deals:
            if int(getattr(d, "entry", 1)) == int(getattr(self.mt5, "DEAL_ENTRY_OUT", 1)):
                out.append(
                    {
                        "ticket": int(d.ticket),
                        "order": int(getattr(d, "order", 0)),
                        "symbol": str(d.symbol),
                        "volume": float(d.volume),
                        "price": float(d.price),
                        "profit": float(d.profit),
                        "commission": float(getattr(d, "commission", 0.0)),
                        "swap": float(getattr(d, "swap", 0.0)),
                        "comment": str(getattr(d, "comment", "")),
                        "time": datetime.fromtimestamp(int(d.time), timezone.utc).isoformat(),
                    }
                )
        return out[-50:]

    def _collect_market_data(self) -> dict[str, Any]:
        tf_map = {
            "M5": getattr(self.mt5, "TIMEFRAME_M5", 5),
            "M15": getattr(self.mt5, "TIMEFRAME_M15", 15),
            "M30": getattr(self.mt5, "TIMEFRAME_M30", 30),
            "H1": getattr(self.mt5, "TIMEFRAME_H1", 16385),
            "H4": getattr(self.mt5, "TIMEFRAME_H4", 16388),
            "D1": getattr(self.mt5, "TIMEFRAME_D1", 16408),
        }
        market: dict[str, Any] = {}
        for sym in SYMBOLS:
            if not self.mt5.symbol_select(sym, True):
                continue
            info = self.mt5.symbol_info(sym)
            tick = self.mt5.symbol_info_tick(sym)
            if info is None or tick is None:
                continue
            p_size = _pip_size(sym)
            spread_pips = float(tick.ask - tick.bid) / p_size if p_size > 0 else 0.0
            bars_by_tf: dict[str, list[dict[str, Any]]] = {}
            for tf_name, tf_val in tf_map.items():
                raw = self.mt5.copy_rates_from_pos(sym, tf_val, 0, 220)
                if raw is not None and len(raw) > 0:
                    bars_by_tf[tf_name] = [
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
            if bars_by_tf:
                market[sym] = {
                    "spec": {
                        "symbol": sym,
                        "bid": float(tick.bid),
                        "ask": float(tick.ask),
                        "spread_pips": round(spread_pips, 2),
                        "digits": int(info.digits),
                        "volume_min": float(info.volume_min or 0.01),
                        "volume_max": float(info.volume_max or 100.0),
                        "volume_step": float(info.volume_step or 0.01),
                        "contract_size": float(getattr(info, "trade_contract_size", 100_000.0) or 100_000.0),
                        "tick_value": float(getattr(info, "trade_tick_value", 1.0) or 1.0),
                        "tick_size": float(getattr(info, "trade_tick_size", info.point) or 0.00001),
                    },
                    "bars": bars_by_tf,
                }
        return market

    def snapshot(self, include_market: bool = True) -> dict[str, Any]:
        if not self.mt5.initialize():
            return {"terminal_connected": False, "account_login": "", "broker_server": "", "balance": 0, "equity": 0, "margin_free": 0, "error": str(self.mt5.last_error())}
        account = self.mt5.account_info()
        terminal = self.mt5.terminal_info()
        if account is None or terminal is None:
            return {"terminal_connected": False, "account_login": "", "broker_server": "", "balance": 0, "equity": 0, "margin_free": 0, "error": str(self.mt5.last_error())}
        is_demo = int(account.trade_mode) == int(self.mt5.ACCOUNT_TRADE_MODE_DEMO)
        return {
            "terminal_connected": bool(terminal.connected),
            "account_login": str(account.login),
            "broker_server": str(account.server),
            "account_mode": "demo" if is_demo else "live",
            "currency": str(getattr(account, "currency", "USD") or "USD"),
            "leverage": int(getattr(account, "leverage", 100) or 100),
            "balance": float(account.balance),
            "equity": float(account.equity),
            "margin_used": float(getattr(account, "margin", 0.0)),
            "margin_free": float(account.margin_free),
            "terminal_version": str(self.mt5.version()),
            "open_positions": self._collect_positions() if terminal.connected else [],
            "historical_deals": self._collect_deals() if terminal.connected else [],
            "market_data": self._collect_market_data() if (terminal.connected and include_market) else None,
            "error": None if terminal.connected else "MT5 terminal is not connected to broker.",
        }

    def execute_command(self, command: dict[str, Any]) -> dict[str, Any]:
        cmd_type = command.get("command_type")
        if cmd_type == "SYNC_POSITIONS":
            return {"ticket": 0, "open_positions": self._collect_positions(), "historical_deals": self._collect_deals()}
        if cmd_type in {"CLOSE_POSITION", "MODIFY_SL_TP", "MOVE_BREAKEVEN"}:
            return self._execute_position_command(command)
        return self.execute_order(command)

    def _execute_position_command(self, command: dict[str, Any]) -> dict[str, Any]:
        if not EXECUTION_ENABLED:
            raise RuntimeError("Local order execution is disabled.")
        account = self.mt5.account_info()
        terminal = self.mt5.terminal_info()
        if account is None or terminal is None or not terminal.connected:
            raise RuntimeError("MT5 terminal is not connected.")
        if int(account.trade_mode) != int(self.mt5.ACCOUNT_TRADE_MODE_DEMO):
            raise RuntimeError("Acebot connector currently permits demo accounts only.")

        payload = command.get("payload") or {}
        ticket = int(payload.get("ticket", 0))
        pos_list = self.mt5.positions_get(ticket=ticket) or []
        if not pos_list:
            return {"rejected": True, "comment": f"Position {ticket} not found."}
        p = pos_list[0]
        cmd_type = command.get("command_type")

        if cmd_type == "CLOSE_POSITION":
            tick = self.mt5.symbol_info_tick(p.symbol)
            if tick is None:
                raise RuntimeError(f"No live quote for {p.symbol}.")
            is_buy = int(p.type) == int(self.mt5.POSITION_TYPE_BUY)
            req = {
                "action": self.mt5.TRADE_ACTION_DEAL,
                "position": ticket,
                "symbol": p.symbol,
                "volume": float(p.volume),
                "type": self.mt5.ORDER_TYPE_SELL if is_buy else self.mt5.ORDER_TYPE_BUY,
                "price": float(tick.bid if is_buy else tick.ask),
                "deviation": 20,
                "magic": 6242026,
                "comment": f"ACEBOT-CLOSE-{str(command.get('command_id', ''))[:8]}",
                "type_time": self.mt5.ORDER_TIME_GTC,
                "type_filling": int(getattr(self.mt5, "ORDER_FILLING_IOC", 2)),
            }
            res = self.mt5.order_send(req)
            if res is None:
                raise RuntimeError(f"MT5 close order returned no result: {self.mt5.last_error()}")
            if int(res.retcode) != int(self.mt5.TRADE_RETCODE_DONE):
                return {"rejected": True, "retcode": int(res.retcode), "comment": str(res.comment)}
            return {"ticket": ticket, "closed_price": float(res.price), "retcode": int(res.retcode), "comment": str(res.comment)}

        # MODIFY_SL_TP or MOVE_BREAKEVEN
        sl = float(p.price_open) if cmd_type == "MOVE_BREAKEVEN" else float(payload.get("stop_loss", p.sl))
        tp = float(p.tp) if cmd_type == "MOVE_BREAKEVEN" else float(payload.get("take_profit") or p.tp or 0.0)
        req = {
            "action": self.mt5.TRADE_ACTION_SLTP,
            "position": ticket,
            "symbol": p.symbol,
            "sl": sl,
            "tp": tp,
        }
        res = self.mt5.order_send(req)
        if res is None:
            raise RuntimeError(f"MT5 SL/TP modify returned no result: {self.mt5.last_error()}")
        if int(res.retcode) != int(self.mt5.TRADE_RETCODE_DONE):
            return {"rejected": True, "retcode": int(res.retcode), "comment": str(res.comment)}
        return {"ticket": ticket, "sl": sl, "tp": tp, "retcode": int(res.retcode), "comment": str(res.comment)}

    def execute_order(self, command: dict[str, Any]) -> dict[str, Any]:
        if not EXECUTION_ENABLED:
            raise RuntimeError("Local order execution is disabled. Set ACEBOT_ENABLE_ORDER_EXECUTION=true only for demo testing.")
        account = self.mt5.account_info()
        terminal = self.mt5.terminal_info()
        if account is None or terminal is None or not terminal.connected:
            raise RuntimeError("MT5 terminal is not connected.")
        if int(account.trade_mode) != int(self.mt5.ACCOUNT_TRADE_MODE_DEMO):
            raise RuntimeError("Acebot connector currently permits demo accounts only.")
        if command.get("command_type") not in {"PLACE_APPROVED_ORDER", "PLACE_AUTO_ORDER"}:
            raise RuntimeError("Unsupported command type.")
        expires_at = command.get("expires_at")
        if not expires_at:
            raise RuntimeError("Command has no expiry; refusing execution.")
        expiry = datetime.fromisoformat(str(expires_at).replace("Z", "+00:00"))
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)
        if expiry <= datetime.now(timezone.utc):
            raise RuntimeError("Command expired before local execution.")
        payload = command.get("payload") or {}
        if payload.get("mode") != "mt5":
            raise RuntimeError("Only authorized MT5 demo commands are accepted.")
        symbol = str(payload.get("symbol", "")).strip()
        side = str(payload.get("side", "")).lower()
        volume = float(payload.get("volume", 0))
        stop_loss = float(payload.get("stop_loss", 0))
        take_profit = float(payload.get("take_profit", 0))
        command_id = str(command.get("command_id", ""))
        if not symbol or side not in {"buy", "sell"} or volume <= 0 or stop_loss <= 0 or take_profit <= 0 or not command_id:
            raise RuntimeError("Order command is missing valid required fields.")
        if not self.mt5.symbol_select(symbol, True):
            raise RuntimeError(f"Unable to select symbol {symbol}: {self.mt5.last_error()}")
        info = self.mt5.symbol_info(symbol)
        tick = self.mt5.symbol_info_tick(symbol)
        if info is None or tick is None:
            raise RuntimeError(f"No live symbol quote is available for {symbol}.")
        if volume < float(info.volume_min) or volume > float(info.volume_max):
            raise RuntimeError("Requested volume is outside the broker's permitted range.")
        step = float(info.volume_step or 0.01)
        if abs((volume / step) - round(volume / step)) > 1e-6:
            raise RuntimeError("Requested volume does not match the broker's volume step.")
        price = float(tick.ask if side == "buy" else tick.bid)
        if (side == "buy" and not (stop_loss < price < take_profit)) or (side == "sell" and not (take_profit < price < stop_loss)):
            raise RuntimeError("Stop-loss and take-profit are invalid for the current market price.")
        comment = f"ACEBOT-{command_id[:12]}"
        positions = self.mt5.positions_get(symbol=symbol) or []
        for position in positions:
            if str(position.comment).startswith(comment):
                return {"ticket": int(position.ticket), "price": float(position.price_open), "filled_volume": float(position.volume), "idempotent_recovery": True}
        request = {
            "action": self.mt5.TRADE_ACTION_DEAL,
            "symbol": symbol,
            "volume": volume,
            "type": self.mt5.ORDER_TYPE_BUY if side == "buy" else self.mt5.ORDER_TYPE_SELL,
            "price": price,
            "sl": stop_loss,
            "tp": take_profit,
            "deviation": 20,
            "magic": 6242026,
            "comment": comment,
            "type_time": self.mt5.ORDER_TIME_GTC,
            "type_filling": int(info.filling_mode),
        }
        check = self.mt5.order_check(request)
        if check is None or int(check.retcode) != 0:
            raise RuntimeError(f"MT5 order_check rejected the order: {check or self.mt5.last_error()}")
        result = self.mt5.order_send(request)
        if result is None:
            raise RuntimeError(f"MT5 order_send returned no result; reconciliation required: {self.mt5.last_error()}")
        done_partial = int(getattr(self.mt5, "TRADE_RETCODE_DONE_PARTIAL", 10010))
        done_full = int(self.mt5.TRADE_RETCODE_DONE)
        if int(result.retcode) not in {done_full, done_partial}:
            return {"rejected": True, "retcode": int(result.retcode), "comment": str(result.comment)}
        filled_vol = float(getattr(result, "volume", volume) or volume)
        partial = int(result.retcode) == done_partial or (filled_vol + 1e-6 < volume)
        return {
            "ticket": int(result.order or result.deal),
            "price": float(result.price),
            "filled_volume": filled_vol,
            "partial_fill": partial,
            "retcode": int(result.retcode),
            "comment": str(result.comment),
        }

    def reconcile_order(self, command: dict[str, Any]) -> dict[str, Any]:
        """Check live positions and deal history by comment prefix before ever retrying."""
        command_id = str(command.get("command_id", ""))
        comment = f"ACEBOT-{command_id[:12]}"
        payload = command.get("payload") or {}
        symbol = str(payload.get("symbol", "")).strip()
        for pos in self.mt5.positions_get(symbol=symbol) or []:
            if str(pos.comment).startswith(comment):
                return {"found": True, "broker_ticket": int(pos.ticket), "filled_volume": float(pos.volume), "price": float(pos.price_open), "message": "Recovered open position from MT5."}
        end = datetime.now(timezone.utc)
        start = end - timedelta(days=2)
        for deal in self.mt5.history_deals_get(start, end) or []:
            if str(getattr(deal, "comment", "")).startswith(comment):
                return {"found": True, "broker_ticket": int(getattr(deal, "order", 0) or deal.ticket), "filled_volume": float(deal.volume), "price": float(deal.price), "message": "Recovered executed deal from MT5 history."}
        return {"found": False, "message": "No matching order or deal found in MT5 history."}

    def shutdown(self) -> None:
        self.mt5.shutdown()


async def run() -> None:
    if not API_URL or not TOKEN:
        raise RuntimeError("Set ACEBOT_API_URL and ACEBOT_CONNECTOR_TOKEN in the connector .env file.")
    terminal = MT5Terminal()
    headers = {"Authorization": f"Bearer {TOKEN}", "Bypass-Tunnel-Reminder": "true"}
    last_heartbeat = 0.0
    async with httpx.AsyncClient(base_url=API_URL, headers=headers, timeout=15.0) as client:
        verify_res = await client.get("/api/connector/verify")
        verify_res.raise_for_status()
        vinfo = verify_res.json()
        print(
            f"Acebot connector authenticated: {vinfo.get('login')} @ {vinfo.get('server')} "
            f"({vinfo.get('account_mode')}) | Local demo execution enabled: {EXECUTION_ENABLED}"
        )
        while True:
            try:
                now = time.monotonic()
                if now - last_heartbeat >= HEARTBEAT_SECONDS:
                    snapshot = terminal.snapshot(include_market=True)
                    response = await client.post("/api/connector/heartbeat", json=snapshot)
                    response.raise_for_status()
                    last_heartbeat = now
                    print(f"Heartbeat: {response.json().get('status', 'accepted')}")
                pulled = await client.post("/api/connector/commands/pull")
                pulled.raise_for_status()
                body = pulled.json()
                for rec_cmd in body.get("reconcile_commands", []):
                    rec_res = await asyncio.to_thread(terminal.reconcile_order, rec_cmd)
                    await client.post("/api/connector/reconcile", json={"command_id": rec_cmd["command_id"], **rec_res})
                for command in body.get("commands", []):
                    if not EXECUTION_ENABLED and command.get("command_type") != "SYNC_POSITIONS":
                        continue
                    try:
                        result = await asyncio.to_thread(terminal.execute_command, command)
                        if result.get("rejected"):
                            report = {"command_id": command["command_id"], "outcome": "REJECTED", "message": result.get("comment", "Broker rejected order."), "broker_result": result}
                        elif result.get("partial_fill"):
                            report = {"command_id": command["command_id"], "outcome": "PARTIALLY_FILLED", "broker_ticket": result["ticket"], "message": "Broker partially filled order.", "broker_result": result}
                        else:
                            report = {"command_id": command["command_id"], "outcome": "EXECUTED", "broker_ticket": result["ticket"], "message": "Broker confirmed order.", "broker_result": result}
                        posted = await client.post("/api/connector/executions/report", json=report)
                        posted.raise_for_status()
                        print(f"Command {command['command_id']}: {posted.json().get('status')}")
                    except Exception as exc:
                        msg = str(exc)
                        needs_reconcile = "reconciliation required" in msg.lower() or "no result" in msg.lower()
                        print(f"Command {command.get('command_id')} failed ({'reconcile' if needs_reconcile else 'terminal'}): {msg}")
                        await client.post(
                            "/api/connector/executions/report",
                            json={
                                "command_id": command["command_id"],
                                "outcome": "FAILED",
                                "message": msg[:900],
                                "broker_result": {"reconciliation_required": needs_reconcile},
                            },
                        )
                await asyncio.sleep(POLL_SECONDS)
            except (httpx.HTTPError, RuntimeError) as exc:
                print(f"Connector warning: {exc}")
                await asyncio.sleep(POLL_SECONDS)


if __name__ == "__main__":
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        print("Acebot connector stopped by user.")
