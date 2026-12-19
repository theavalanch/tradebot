from __future__ import annotations

import math
import random
from typing import Any

from app.engine.ai_engine import analyze_smc_structure, bars_to_df, compute_indicators


def run_advanced_backtest(
    symbol: str,
    timeframe: str,
    bars: list[dict[str, Any]],
    initial_balance: float = 1000.0,
    leverage: int = 100,
    risk_per_trade_pct: float = 0.5,
    spread_pips: float = 1.2,
    commission_per_lot: float = 3.5,
    slippage_pips: float = 0.3,
) -> dict[str, Any]:
    """
    Historical backtest with spread/commission/slippage modeling, walk-forward fold stats,
    and 200-run Monte Carlo drawdown distribution.
    """
    if len(bars) < 140:
        raise ValueError("At least 140 historical bars are required.")

    df = bars_to_df(bars)
    ind_df = compute_indicators(df)
    p_size = 0.01 if ("JPY" in symbol.upper() or symbol.upper().startswith(("XAU", "XAG"))) else 0.0001
    cost_price = (spread_pips + slippage_pips) * p_size

    balance = float(initial_balance)
    peak = balance
    max_dd = 0.0
    equity_curve: list[dict[str, Any]] = []
    trades: list[dict[str, Any]] = []
    open_pos: dict[str, Any] | None = None

    for i in range(60, len(df)):
        bar = df.iloc[i]
        high, low, close = float(bar["high"]), float(bar["low"]), float(bar["close"])
        ts = bar["time"].isoformat() if hasattr(bar["time"], "isoformat") else str(bar["time"])

        if open_pos is not None:
            hit_sl = (open_pos["side"] == "buy" and low <= open_pos["sl"]) or (
                open_pos["side"] == "sell" and high >= open_pos["sl"]
            )
            hit_tp = (open_pos["side"] == "buy" and high >= open_pos["tp"]) or (
                open_pos["side"] == "sell" and low <= open_pos["tp"]
            )
            exit_px = open_pos["sl"] if hit_sl else (open_pos["tp"] if hit_tp else None)
            if exit_px is not None:
                r_dist = abs(open_pos["entry"] - open_pos["sl"])
                r_mult = (
                    (exit_px - open_pos["entry"]) / r_dist
                    if open_pos["side"] == "buy"
                    else (open_pos["entry"] - exit_px) / r_dist
                )
                net_pnl = open_pos["risk_cash"] * r_mult - (commission_per_lot * 0.01)
                balance += net_pnl
                peak = max(peak, balance)
                dd = ((peak - balance) / peak * 100.0) if peak > 0 else 0.0
                max_dd = max(max_dd, dd)
                trades.append({"pnl": round(net_pnl, 2), "r": round(r_mult, 2), "exit_time": ts, "idx": i})
                open_pos = None

        if i % 3 == 0 or i == len(df) - 1:
            equity_curve.append({"time": ts, "balance": round(balance, 2)})

        if open_pos is not None or i >= len(df) - 2:
            continue

        window = df.iloc[: i + 1]
        last_ind = ind_df.iloc[i]
        atr = float(last_ind["atr_14"])
        struct = analyze_smc_structure(window, atr)
        ema_dir = 0.5 if last_ind["ema_9"] > last_ind["ema_21"] else -0.5
        score = 0.55 * ema_dir + 0.45 * struct["structure_score"]

        if score >= 0.25:
            side = "buy"
            entry = close + cost_price * 0.5
            sl = entry - max(atr * 1.4, p_size * 10)
            tp = entry + (entry - sl) * 2.0
        elif score <= -0.25:
            side = "sell"
            entry = close - cost_price * 0.5
            sl = entry + max(atr * 1.4, p_size * 10)
            tp = entry - (sl - entry) * 2.0
        else:
            continue

        open_pos = {
            "side": side,
            "entry": entry,
            "sl": sl,
            "tp": tp,
            "risk_cash": balance * (risk_per_trade_pct / 100.0),
        }

    total = len(trades)
    wins = [t for t in trades if t["pnl"] > 0]
    losses = [t for t in trades if t["pnl"] <= 0]
    win_rate = (len(wins) / total * 100.0) if total else 0.0
    gp = sum(t["pnl"] for t in wins)
    gl = abs(sum(t["pnl"] for t in losses))
    pf = (gp / gl) if gl > 0 else (gp if gp > 0 else 0.0)
    ev = (sum(t["pnl"] for t in trades) / total) if total else 0.0

    if total >= 2:
        rets = [t["pnl"] / initial_balance for t in trades]
        mu = sum(rets) / len(rets)
        sd = math.sqrt(sum((r - mu) ** 2 for r in rets) / (len(rets) - 1))
        sharpe = (mu / sd) * math.sqrt(total) if sd > 0 else 0.0
    else:
        sharpe = 0.0

    # Walk-forward 3-fold breakdown
    wf_folds = []
    if total >= 3:
        chunk = max(1, total // 3)
        for f in range(3):
            sub = trades[f * chunk : (f + 1) * chunk if f < 2 else total]
            if sub:
                wf_folds.append(
                    {
                        "fold": f + 1,
                        "trades": len(sub),
                        "pnl": round(sum(x["pnl"] for x in sub), 2),
                        "win_rate": round(len([x for x in sub if x["pnl"] > 0]) / len(sub) * 100.0, 1),
                    }
                )

    # Monte Carlo 200-iteration bootstrap
    rng = random.Random(42)
    mc_dds: list[float] = []
    pnls = [t["pnl"] for t in trades]
    if pnls:
        for _ in range(200):
            sample = [rng.choice(pnls) for _ in range(len(pnls))]
            eq = initial_balance
            pk = eq
            mdd = 0.0
            for p in sample:
                eq += p
                pk = max(pk, eq)
                mdd = max(mdd, ((pk - eq) / pk * 100.0) if pk > 0 else 0.0)
            mc_dds.append(mdd)
        mc_dds.sort()
        mc_p95_dd = mc_dds[int(0.95 * (len(mc_dds) - 1))]
    else:
        mc_p95_dd = 0.0

    return {
        "symbol": symbol.upper(),
        "timeframe": timeframe.upper(),
        "bars_tested": len(df),
        "initial_balance": initial_balance,
        "leverage": leverage,
        "total_trades": total,
        "win_rate": round(win_rate, 2),
        "profit_factor": round(pf, 2),
        "max_drawdown_pct": round(max_dd, 2),
        "sharpe_ratio": round(sharpe, 2),
        "expected_value": round(ev, 2),
        "monte_carlo_p95_dd": round(mc_p95_dd, 2),
        "walk_forward": wf_folds,
        "equity_curve": equity_curve[-100:],
    }
