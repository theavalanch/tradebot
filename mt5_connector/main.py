"""Acebot Windows MT5 connector bootstrap.

This first milestone verifies the local terminal and maintains a secure outbound
connection. Live order execution intentionally remains disabled until the
execution adapter and end-to-end demo tests are completed.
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

    def shutdown(self) -> None:
        self.mt5.shutdown()


async def run() -> None:
    if not API_URL or not TOKEN:
        raise RuntimeError("Set ACEBOT_API_URL and ACEBOT_CONNECTOR_TOKEN in the connector .env file.")
    terminal = MT5Terminal()
    headers = {"Authorization": f"Bearer {TOKEN}"}
    last_heartbeat = 0.0
    async with httpx.AsyncClient(base_url=API_URL, headers=headers, timeout=15.0) as client:
        print("Acebot connector started. Live order execution is disabled in this build.")
        while True:
            try:
                now = time.monotonic()
                if now - last_heartbeat >= HEARTBEAT_SECONDS:
                    snapshot = terminal.snapshot()
                    response = await client.post("/api/connector/heartbeat", json=snapshot)
                    response.raise_for_status()
                    last_heartbeat = now
                    print(f"Heartbeat: {response.json().get('status', 'accepted')}")
                # Do not claim commands until the execution adapter has passed demo testing.
                if EXECUTION_ENABLED:
                    print("Execution flag is set, but this connector build has no approved order adapter. Refusing execution.")
                await asyncio.sleep(POLL_SECONDS)
            except (httpx.HTTPError, RuntimeError) as exc:
                print(f"Connector warning: {exc}")
                await asyncio.sleep(POLL_SECONDS)


if __name__ == "__main__":
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        print("Acebot connector stopped by user.")
