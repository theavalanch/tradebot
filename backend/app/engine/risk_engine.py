from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from app.models.domain import AccountTradingAuthorization, MT5Account, RiskSetting, Trade


def current_fx_session(now: datetime | None = None) -> str:
    hr = (now or datetime.now(timezone.utc)).hour
    if 7 <= hr < 13:
        return "LONDON"
    if 13 <= hr < 21:
        return "NEW_YORK"
    return "ASIAN"


def is_within_trading_hours(start_hour: int, end_hour: int, now: datetime | None = None) -> bool:
    hr = (now or datetime.now(timezone.utc)).hour
    if start_hour <= end_hour:
        return start_hour <= hr <= end_hour
    return hr >= start_hour or hr <= end_hour


@dataclass
class FeasibilityResult:
    allowed: bool
    volume: float
    margin_required: float
    estimated_risk_amount: float
    rejection_reason: str | None = None


def evaluate_leverage_and_risk(
    account: MT5Account,
    risk: RiskSetting,
    symbol: str,
    side: str,
    entry_price: float,
    stop_loss: float | None,
    spread_pips: float,
    symbol_spec: dict[str, Any],
    open_trades: list[Trade],
    daily_realized_pnl: float,
    peak_equity: float | None = None,
    account_auth: AccountTradingAuthorization | None = None,
    now: datetime | None = None,
) -> FeasibilityResult:
    """
    Leverage-aligned risk and $5+ account feasibility engine.
    Checks broker min lot, leverage-based margin requirement, risk-per-trade limit,
    daily loss, max drawdown, open trades, correlation, spread, session, trading hours, and emergency stop.
    """
    if risk.emergency_stop:
        return FeasibilityResult(False, 0.0, 0.0, 0.0, "Emergency stop is active.")

    if stop_loss is None or stop_loss <= 0:
        return FeasibilityResult(False, 0.0, 0.0, 0.0, "Mandatory stop-loss is required.")

    if (side == "buy" and stop_loss >= entry_price) or (side == "sell" and stop_loss <= entry_price):
        return FeasibilityResult(False, 0.0, 0.0, 0.0, "Invalid stop-loss geometry relative to entry.")

    allowed_instruments = json.loads(risk.allowed_instruments_json or "[]")
    if allowed_instruments and symbol.upper() not in [s.upper() for s in allowed_instruments]:
        return FeasibilityResult(False, 0.0, 0.0, 0.0, f"Instrument {symbol} is not in user's allowed list.")

    if account_auth is not None:
        auth_instruments = json.loads(account_auth.allowed_instruments_json or "[]")
        if auth_instruments and symbol.upper() not in [s.upper() for s in auth_instruments]:
            return FeasibilityResult(False, 0.0, 0.0, 0.0, f"Instrument {symbol} is not permitted in this account's authorization.")

    hrs_start = int(risk.trading_hours_start if getattr(risk, "trading_hours_start", None) is not None else 0)
    hrs_end = int(risk.trading_hours_end if getattr(risk, "trading_hours_end", None) is not None else 23)
    if not is_within_trading_hours(hrs_start, hrs_end, now=now):
        return FeasibilityResult(False, 0.0, 0.0, 0.0, f"Outside configured trading hours ({hrs_start:02d}:00-{hrs_end:02d}:59 UTC).")

    allowed_sessions = json.loads(risk.allowed_sessions_json or "[]")
    sess = current_fx_session(now=now)
    if allowed_sessions and sess not in allowed_sessions:
        return FeasibilityResult(False, 0.0, 0.0, 0.0, f"Current session ({sess}) is disabled in risk settings.")

    max_spread = float(risk.max_spread_pips if risk.max_spread_pips is not None else 2.5)
    if spread_pips > max_spread:
        recommended_spread = round(max(spread_pips * 1.25, spread_pips + 3.0), 1)
        return FeasibilityResult(
            False,
            0.0,
            0.0,
            0.0,
            f"Spread {spread_pips:.2f} pips exceeds max {max_spread:.2f}. Advice: raise Max Spread to >= {recommended_spread:.1f} pips for {symbol.upper()} in Permissions & Risk.",
        )

    max_open = int(risk.max_open_trades if risk.max_open_trades is not None else 3)
    if account_auth is not None:
        max_open = min(max_open, int(account_auth.max_open_positions))
    if len(open_trades) >= max_open:
        return FeasibilityResult(False, 0.0, 0.0, 0.0, f"Max open trades ({max_open}) reached.")

    if any(t.symbol.upper() == symbol.upper() and t.side.lower() == side.lower() for t in open_trades):
        return FeasibilityResult(False, 0.0, 0.0, 0.0, f"Duplicate {side.upper()} position already open on {symbol}.")

    # Correlated currency exposure
    base_ccy = symbol.upper()[:3]
    max_corr = int(risk.max_correlated_exposure if risk.max_correlated_exposure is not None else 2)
    corr_count = sum(1 for t in open_trades if base_ccy in t.symbol.upper()[:6])
    if corr_count >= max_corr:
        return FeasibilityResult(False, 0.0, 0.0, 0.0, f"Max correlated exposure ({max_corr}) reached for {base_ccy}.")

    equity = float(account.equity or account.balance or 0.0)
    free_margin = float(account.margin_free or equity)
    leverage = max(1, int(account.leverage or 100))

    if equity < 5.0:
        return FeasibilityResult(False, 0.0, 0.0, 0.0, f"Account equity (${equity:.2f}) is below the $5.00 platform minimum.")

    # Daily loss & account drawdown checks
    max_daily_pct = float(risk.max_daily_loss_pct if risk.max_daily_loss_pct is not None else 2.0)
    if account_auth is not None:
        max_daily_pct = min(max_daily_pct, float(account_auth.max_daily_loss_pct))
    max_dd_pct = float(risk.max_drawdown_pct if risk.max_drawdown_pct is not None else 10.0)
    max_daily_loss_cash = equity * (max_daily_pct / 100.0)
    if daily_realized_pnl <= -max_daily_loss_cash:
        return FeasibilityResult(False, 0.0, 0.0, 0.0, f"Daily loss limit (-{max_daily_pct}%) reached; trading halted.")

    ref_peak = max(peak_equity or equity, equity)
    dd_pct = ((ref_peak - equity) / ref_peak) * 100.0 if ref_peak > 0 else 0.0
    if dd_pct >= max_dd_pct:
        return FeasibilityResult(False, 0.0, 0.0, 0.0, f"Max account drawdown ({max_dd_pct}%) reached.")

    # Broker contract specs & leverage-aligned margin
    vol_min = float(symbol_spec.get("volume_min", 0.01))
    user_max_lot = float(risk.max_lot_size)
    if account_auth is not None:
        user_max_lot = min(user_max_lot, float(account_auth.max_lot_size))
    vol_max = min(user_max_lot, float(symbol_spec.get("volume_max", user_max_lot)))
    vol_step = float(symbol_spec.get("volume_step", 0.01))
    contract_size = float(symbol_spec.get("contract_size", 100_000.0))
    tick_size = float(symbol_spec.get("tick_size", 0.00001))
    tick_value = float(symbol_spec.get("tick_value", 1.0))

    margin_per_lot = (contract_size * entry_price) / leverage
    min_lot_margin = margin_per_lot * vol_min
    usable_margin = free_margin * 0.80  # Keep 20% buffer above stop-out

    if min_lot_margin > usable_margin:
        return FeasibilityResult(
            False,
            0.0,
            round(min_lot_margin, 2),
            0.0,
            f"Insufficient margin at 1:{leverage} leverage: min lot {vol_min} needs ${min_lot_margin:.2f}, usable margin ${usable_margin:.2f}.",
        )

    sl_dist = abs(entry_price - stop_loss)
    loss_per_lot = (sl_dist / tick_size) * tick_value if tick_size > 0 else 0.0
    if loss_per_lot <= 0:
        return FeasibilityResult(False, 0.0, 0.0, 0.0, "Invalid tick specification for risk calculation.")

    effective_risk_pct = float(risk.risk_per_trade_pct)
    if account_auth is not None:
        effective_risk_pct = min(effective_risk_pct, float(account_auth.risk_per_trade_pct))
    max_risk_cash = equity * (effective_risk_pct / 100.0)
    min_lot_risk = loss_per_lot * vol_min
    if min_lot_risk > max_risk_cash:
        needed_risk_pct = round((min_lot_risk / equity) * 100.0 + 0.1, 2) if equity > 0 else 1.0
        needed_equity = round((min_lot_risk / max(effective_risk_pct / 100.0, 0.001)), 2)
        return FeasibilityResult(
            False,
            0.0,
            round(min_lot_margin, 2),
            round(min_lot_risk, 2),
            f"Small-account protection: min lot {vol_min} risks ${min_lot_risk:.2f}, exceeding {effective_risk_pct}% (${max_risk_cash:.2f}). Advice: set Risk/Trade >= {needed_risk_pct}% or fund equity >= ${needed_equity:.2f}.",
        )

    lots_by_risk = max_risk_cash / loss_per_lot
    lots_by_margin = usable_margin / margin_per_lot if margin_per_lot > 0 else vol_max
    raw_lots = min(lots_by_risk, lots_by_margin, vol_max)
    stepped = math.floor(raw_lots / vol_step) * vol_step
    final_vol = round(max(vol_min, stepped), 2)

    return FeasibilityResult(
        allowed=True,
        volume=final_vol,
        margin_required=round(margin_per_lot * final_vol, 2),
        estimated_risk_amount=round(loss_per_lot * final_vol, 2),
    )
