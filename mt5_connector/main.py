"""Acebot Windows MT5 connector.

Order execution is opt-in, demo-account-only, and performed locally by the
Windows terminal. A command is never automatically replayed after an uncertain
broker response; it is left for server-side reconciliation.
"""
from __future__ import annotations

import asyncio
import os
import platform
import time
from typing import Any

import httpx
from dotenv import load_dotenv

load_dotenv()
API_URL = os.environ.get("ACEBOT_API_URL", "").rstrip("/")
TOKEN = os.environ.get("ACEBOT_CONNECTOR_TOKEN", "")
POLL_SECONDS = max(2, int(os.environ.get("ACEBOT_POLL_SECONDS", "5")))
HEARTBEAT_SECONDS = max(5, int(os.environ.get("ACEBOT_HEARTBEAT_SECONDS", "15")))
EXECUTION_ENABLED = os.environ.get("ACEBOT_ENABLE_ORDER_EXECUTION", "false").lower() == "true"


class MT5Terminal:
    def __init__(self) -> None:
        if platform.system() != "Windows":
            raise RuntimeError("The official MetaTrader5 Python integration requires Windows.")
        try:
            import MetaTrader5 as mt5
        except ImportError as exc:
            raise RuntimeError("Install the MetaTrader5 package on the Windows computer running MT5.") from exc
        self.mt5 = mt5

    def snapshot(self) -> dict[str, Any]:
        if not self.mt5.initialize():
            return {"terminal_connected": False, "account_login": "", "broker_server": "", "balance": 0, "equity": 0, "margin_free": 0, "error": str(self.mt5.last_error())}
        account = self.mt5.account_info()
        terminal = self.mt5.terminal_info()
        if account is None or terminal is None:
            return {"terminal_connected": False, "account_login": "", "broker_server": "", "balance": 0, "equity": 0, "margin_free": 0, "error": str(self.mt5.last_error())}
        return {
            "terminal_connected": bool(terminal.connected),
            "account_login": str(account.login),
            "broker_server": str(account.server),
            "balance": float(account.balance),
            "equity": float(account.equity),
            "margin_free": float(account.margin_free),
            "terminal_version": str(self.mt5.version()),
            "error": None if terminal.connected else "MT5 terminal is not connected to broker.",
        }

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
        from datetime import datetime, timezone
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
        # Idempotency guard: if a previous attempt reached the broker, do not send
        # a second order with the same command comment.
        positions = self.mt5.positions_get(symbol=symbol) or []
        for position in positions:
            if str(position.comment).startswith(comment):
                return {"ticket": int(position.ticket), "price": float(position.price_open), "idempotent_recovery": True}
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
            # Outcome is uncertain; do not report FAILED or retry automatically.
            raise RuntimeError(f"MT5 order_send returned no result; reconciliation required: {self.mt5.last_error()}")
        if int(result.retcode) not in {int(self.mt5.TRADE_RETCODE_DONE), int(self.mt5.TRADE_RETCODE_DONE_PARTIAL)}:
            return {"rejected": True, "retcode": int(result.retcode), "comment": str(result.comment)}
        return {"ticket": int(result.order or result.deal), "price": float(result.price), "retcode": int(result.retcode), "comment": str(result.comment)}

    def shutdown(self) -> None:
        self.mt5.shutdown()


async def run() -> None:
    if not API_URL or not TOKEN:
        raise RuntimeError("Set ACEBOT_API_URL and ACEBOT_CONNECTOR_TOKEN in the connector .env file.")
    terminal = MT5Terminal()
    headers = {"Authorization": f"Bearer {TOKEN}"}
    last_heartbeat = 0.0
    async with httpx.AsyncClient(base_url=API_URL, headers=headers, timeout=15.0) as client:
        print(f"Acebot connector started. Local demo execution enabled: {EXECUTION_ENABLED}")
        while True:
            try:
                now = time.monotonic()
                if now - last_heartbeat >= HEARTBEAT_SECONDS:
                    snapshot = terminal.snapshot()
                    response = await client.post("/api/connector/heartbeat", json=snapshot)
                    response.raise_for_status()
                    last_heartbeat = now
                    print(f"Heartbeat: {response.json().get('status', 'accepted')}")
                if EXECUTION_ENABLED:
                    pulled = await client.post("/api/connector/commands/pull")
                    pulled.raise_for_status()
                    for command in pulled.json().get("commands", []):
                        try:
                            result = await asyncio.to_thread(terminal.execute_order, command)
                            if result.get("rejected"):
                                report = {"command_id": command["command_id"], "outcome": "REJECTED", "message": result.get("comment", "Broker rejected order."), "broker_result": result}
                            else:
                                report = {"command_id": command["command_id"], "outcome": "EXECUTED", "broker_ticket": result["ticket"], "message": "Broker confirmed order.", "broker_result": result}
                            posted = await client.post("/api/connector/executions/report", json=report)
                            posted.raise_for_status()
                            print(f"Command {command['command_id']}: {posted.json().get('status')}")
                        except Exception as exc:
                            # Do not report a failed order when broker acceptance is uncertain.
                            # Server lease recovery will quarantine it for reconciliation.
                            print(f"Command {command.get('command_id')} requires reconciliation: {exc}")
                await asyncio.sleep(POLL_SECONDS)
            except (httpx.HTTPError, RuntimeError) as exc:
                print(f"Connector warning: {exc}")
                await asyncio.sleep(POLL_SECONDS)


if __name__ == "__main__":
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        print("Acebot connector stopped by user.")
