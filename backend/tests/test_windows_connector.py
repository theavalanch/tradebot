from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import mt5_connector.main as connector_mod  # noqa: E402
from mt5_connector.main import MT5Terminal  # noqa: E402


class _MockMT5:
    ACCOUNT_TRADE_MODE_DEMO = 0
    ACCOUNT_TRADE_MODE_REAL = 2
    ORDER_TYPE_BUY = 0
    ORDER_TYPE_SELL = 1
    POSITION_TYPE_BUY = 0
    POSITION_TYPE_SELL = 1
    TRADE_ACTION_DEAL = 1
    TRADE_ACTION_SLTP = 6
    ORDER_TIME_GTC = 0
    ORDER_FILLING_IOC = 1
    TRADE_RETCODE_DONE = 10009
    TRADE_RETCODE_DONE_PARTIAL = 10010
    DEAL_ENTRY_OUT = 1

    def __init__(self, trade_mode: int = 0, order_result: object | None = None, deals: list | None = None, positions: list | None = None):
        self.trade_mode = trade_mode
        self.order_result = order_result
        self.deals = deals or []
        self._positions = positions
        self.sent_requests: list[dict] = []

    def initialize(self) -> bool:
        return True

    def shutdown(self) -> None:
        return None

    def last_error(self):
        return (0, "OK")

    def version(self):
        return (500, 4410, "MockMT5")

    def terminal_info(self):
        return SimpleNamespace(connected=True)

    def account_info(self):
        return SimpleNamespace(
            login=990011,
            server="Exness-MT5Trial",
            balance=1000.0,
            equity=1000.0,
            margin_free=950.0,
            margin=50.0,
            leverage=500,
            currency="USD",
            trade_mode=self.trade_mode,
        )

    def symbol_select(self, symbol: str, enable: bool) -> bool:
        return True

    def symbol_info_tick(self, symbol: str):
        return SimpleNamespace(ask=1.1020, bid=1.1018)

    def symbol_info(self, symbol: str):
        return SimpleNamespace(
            volume_min=0.01,
            volume_max=10.0,
            volume_step=0.01,
            filling_mode=self.ORDER_FILLING_IOC,
            trade_contract_size=100000.0,
            trade_tick_size=0.00001,
            trade_tick_value=1.0,
            point=0.00001,
            digits=5,
            stops_level=5,
        )

    def positions_get(self, ticket: int | None = None, symbol: str | None = None):
        if self._positions is not None:
            pos_list = self._positions
        else:
            pos_list = [
                SimpleNamespace(
                    ticket=1001,
                    symbol="EURUSD",
                    type=0,
                    volume=0.02,
                    price_open=1.1000,
                    price_current=1.1020,
                    sl=1.0980,
                    tp=1.1050,
                    profit=4.0,
                    swap=0.0,
                    comment="",
                )
            ]
        if ticket is not None:
            return [p for p in pos_list if p.ticket == ticket]
        if symbol is not None:
            return [p for p in pos_list if p.symbol == symbol]
        return pos_list

    def order_check(self, req: dict):
        return SimpleNamespace(retcode=0, comment="Done")

    def order_send(self, req: dict):
        self.sent_requests.append(req)
        return self.order_result

    def history_deals_get(self, start, end):
        return self.deals


def test_connector_snapshot_and_live_blocking(monkeypatch) -> None:
    monkeypatch.setattr(connector_mod, "EXECUTION_ENABLED", True)
    term_live = MT5Terminal(mt5_module=_MockMT5(trade_mode=_MockMT5.ACCOUNT_TRADE_MODE_REAL))
    snap = term_live.snapshot(include_market=False)
    assert snap["terminal_connected"] is True
    assert snap["account_mode"] == "live"
    assert snap["account_login"] == "990011"

    future_exp = (datetime.now(timezone.utc) + timedelta(minutes=2)).isoformat()
    try:
        term_live.execute_order(
            {
                "command_id": "cmd-live-1",
                "command_type": "PLACE_APPROVED_ORDER",
                "expires_at": future_exp,
                "payload": {"mode": "mt5", "symbol": "EURUSD", "side": "buy", "volume": 0.01, "stop_loss": 1.0980, "take_profit": 1.1060},
            }
        )
        assert False, "Expected live account execution to be blocked"
    except RuntimeError as exc:
        assert "demo accounts only" in str(exc).lower()


def test_connector_partial_fill_uncertain_reconcile_and_positions(monkeypatch) -> None:
    monkeypatch.setattr(connector_mod, "EXECUTION_ENABLED", True)
    future_exp = (datetime.now(timezone.utc) + timedelta(minutes=2)).isoformat()

    partial_mt5 = _MockMT5(
        order_result=SimpleNamespace(retcode=_MockMT5.TRADE_RETCODE_DONE_PARTIAL, order=55501, deal=88001, volume=0.03, price=1.1020, comment="partial"),
        positions=[],
    )
    term = MT5Terminal(mt5_module=partial_mt5)
    res = term.execute_order(
        {
            "command_id": "cmd-part-1234",
            "command_type": "PLACE_APPROVED_ORDER",
            "expires_at": future_exp,
            "payload": {"mode": "mt5", "symbol": "EURUSD", "side": "buy", "volume": 0.05, "stop_loss": 1.0980, "take_profit": 1.1060},
        }
    )
    assert res["partial_fill"] is True
    assert res["filled_volume"] == 0.03

    # Uncertain order_send returning None -> raises reconciliation required -> reconcile_order finds deal
    uncertain_mt5 = _MockMT5(
        order_result=None,
        positions=[],
        deals=[SimpleNamespace(ticket=99002, order=55502, symbol="EURUSD", volume=0.02, price=1.1019, profit=0.0, comment="ACEBOT-cmd-unc-1234", time=1700000000)],
    )
    term2 = MT5Terminal(mt5_module=uncertain_mt5)
    try:
        term2.execute_order(
            {
                "command_id": "cmd-unc-1234",
                "command_type": "PLACE_APPROVED_ORDER",
                "expires_at": future_exp,
                "payload": {"mode": "mt5", "symbol": "EURUSD", "side": "buy", "volume": 0.02, "stop_loss": 1.0980, "take_profit": 1.1060},
            }
        )
        assert False, "Expected reconciliation required error"
    except RuntimeError as exc:
        assert "reconciliation required" in str(exc).lower()

    rec = term2.reconcile_order({"command_id": "cmd-unc-1234", "payload": {"symbol": "EURUSD"}})
    assert rec["found"] is True
    assert rec["broker_ticket"] == 55502
    assert rec["filled_volume"] == 0.02

    # Position management: MOVE_BREAKEVEN, MODIFY_SL_TP, CLOSE_POSITION
    ok_mt5 = _MockMT5(order_result=SimpleNamespace(retcode=_MockMT5.TRADE_RETCODE_DONE, order=777, deal=888, volume=0.02, price=1.1020, comment="ok"))
    term3 = MT5Terminal(mt5_module=ok_mt5)
    be_res = term3.execute_command({"command_id": "c-be", "command_type": "MOVE_BREAKEVEN", "payload": {"ticket": 1001}})
    assert be_res["sl"] == 1.1000
    mod_res = term3.execute_command({"command_id": "c-mod", "command_type": "MODIFY_SL_TP", "payload": {"ticket": 1001, "stop_loss": 1.1005, "take_profit": 1.1060}})
    assert mod_res["sl"] == 1.1005
    cls_res = term3.execute_command({"command_id": "c-cls", "command_type": "CLOSE_POSITION", "payload": {"ticket": 1001}})
    assert cls_res["ticket"] == 1001
