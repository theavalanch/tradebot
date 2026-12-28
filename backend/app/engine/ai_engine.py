from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
from sklearn.calibration import CalibratedClassifierCV
from sklearn.ensemble import RandomForestClassifier, VotingClassifier
from sklearn.model_selection import TimeSeriesSplit
from xgboost import XGBClassifier

FOREX_INSTRUMENTS = (
    "EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "NZDUSD",
    "USDCAD", "USDCHF", "EURJPY", "GBPJPY", "EURGBP",
)
METALS_INSTRUMENTS = ("XAUUSD", "XAGUSD")
CRYPTO_INSTRUMENTS = ("BTCUSD", "BTCUSDT", "ETHUSD", "ETHUSDT")
ALL_SUPPORTED_INSTRUMENTS = FOREX_INSTRUMENTS + METALS_INSTRUMENTS + CRYPTO_INSTRUMENTS


def classify_asset(symbol: str) -> str:
    s = symbol.upper()
    if any(s.startswith(m[:3]) for m in METALS_INSTRUMENTS):
        return "metals"
    if any(s.startswith(c[:3]) for c in CRYPTO_INSTRUMENTS):
        return "crypto"
    return "forex"


def bars_to_df(bars: list[dict[str, Any]]) -> pd.DataFrame:
    df = pd.DataFrame(bars)
    for col in ("open", "high", "low", "close", "tick_volume"):
        df[col] = pd.to_numeric(df[col]).astype("float64")
    if "time" in df.columns:
        df["time"] = pd.to_datetime(df["time"], utc=True)
    return df.reset_index(drop=True)


def compute_indicators(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    close = out["close"]
    high = out["high"]
    low = out["low"]

    for span in (9, 21, 50, 200):
        out[f"ema_{span}"] = close.ewm(span=span, adjust=False).mean()

    delta = close.diff()
    gains = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    losses = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    rs = gains / losses.replace(0.0, np.nan)
    rsi = 100.0 - (100.0 / (1.0 + rs))
    out["rsi_14"] = rsi.mask((losses == 0) & (gains > 0), 100.0).mask((losses == 0) & (gains == 0), 50.0).fillna(50.0)

    ema12 = close.ewm(span=12, adjust=False).mean()
    ema26 = close.ewm(span=26, adjust=False).mean()
    out["macd"] = ema12 - ema26
    out["macd_signal"] = out["macd"].ewm(span=9, adjust=False).mean()
    out["macd_hist"] = out["macd"] - out["macd_signal"]

    prev_c = close.shift(1)
    tr = pd.concat([high - low, (high - prev_c).abs(), (low - prev_c).abs()], axis=1).max(axis=1)
    out["atr_14"] = tr.ewm(alpha=1 / 14, adjust=False).mean().bfill()

    vol_ma = out["tick_volume"].rolling(20, min_periods=1).mean().replace(0.0, np.nan)
    out["vol_ratio"] = (out["tick_volume"] / vol_ma).fillna(1.0)

    # Bollinger Bands (20, 2.0)
    bb_mid = close.rolling(20, min_periods=1).mean()
    bb_std = close.rolling(20, min_periods=1).std(ddof=0).fillna(0.0)
    out["bb_mid"] = bb_mid
    out["bb_upper"] = bb_mid + 2.0 * bb_std
    out["bb_lower"] = bb_mid - 2.0 * bb_std
    bb_span = (out["bb_upper"] - out["bb_lower"]).replace(0.0, np.nan)
    out["bb_pct_b"] = ((close - out["bb_lower"]) / bb_span).fillna(0.5).clip(-0.5, 1.5)
    out["bb_width"] = (bb_span / bb_mid.replace(0.0, np.nan)).fillna(0.0)

    # ADX(14) & Directional Movement (+DI / -DI)
    up_move = high.diff()
    down_move = -low.diff()
    plus_dm = up_move.where((up_move > down_move) & (up_move > 0), 0.0)
    minus_dm = down_move.where((down_move > up_move) & (down_move > 0), 0.0)
    atr_safe = out["atr_14"].replace(0.0, np.nan)
    plus_di = 100.0 * (plus_dm.ewm(alpha=1 / 14, adjust=False).mean() / atr_safe)
    minus_di = 100.0 * (minus_dm.ewm(alpha=1 / 14, adjust=False).mean() / atr_safe)
    dx = 100.0 * ((plus_di - minus_di).abs() / (plus_di + minus_di).replace(0.0, np.nan))
    out["plus_di"] = plus_di.fillna(20.0)
    out["minus_di"] = minus_di.fillna(20.0)
    out["adx_14"] = dx.ewm(alpha=1 / 14, adjust=False).mean().fillna(20.0)
    return out


def analyze_smc_structure(df: pd.DataFrame, atr: float) -> dict[str, Any]:
    """Analyze Market Structure, BOS, CHoCH, FVG, Liquidity Sweeps, Order Blocks, Supply/Demand, S/R, and Fibonacci."""
    n = len(df)
    highs = df["high"].to_numpy()
    lows = df["low"].to_numpy()
    opens = df["open"].to_numpy()
    closes = df["close"].to_numpy()
    last_close = float(closes[-1])

    swing_highs: list[dict[str, Any]] = []
    swing_lows: list[dict[str, Any]] = []
    for i in range(3, n - 3):
        if highs[i] == highs[i - 3 : i + 4].max():
            swing_highs.append({"idx": i, "price": float(highs[i])})
        if lows[i] == lows[i - 3 : i + 4].min():
            swing_lows.append({"idx": i, "price": float(lows[i])})

    trend = "ranging"
    if len(swing_highs) >= 2 and len(swing_lows) >= 2:
        hh = swing_highs[-1]["price"] > swing_highs[-2]["price"]
        hl = swing_lows[-1]["price"] > swing_lows[-2]["price"]
        lh = swing_highs[-1]["price"] < swing_highs[-2]["price"]
        ll = swing_lows[-1]["price"] < swing_lows[-2]["price"]
        if hh and hl:
            trend = "uptrend"
        elif lh and ll:
            trend = "downtrend"

    bos = choch = None
    if swing_highs and swing_lows:
        sh, sl = swing_highs[-1], swing_lows[-1]
        for idx in range(max(0, n - 20, sh["idx"] + 1), n):
            if closes[idx] > sh["price"]:
                ev = {"direction": "bullish", "level": sh["price"]}
                if trend == "downtrend":
                    choch = ev
                else:
                    bos = ev
                break
        for idx in range(max(0, n - 20, sl["idx"] + 1), n):
            if closes[idx] < sl["price"]:
                ev = {"direction": "bearish", "level": sl["price"]}
                if trend == "uptrend":
                    choch = ev
                else:
                    bos = ev
                break

    fvg_zones: list[dict[str, Any]] = []
    order_blocks: list[dict[str, Any]] = []
    for i in range(max(2, n - 35), n):
        if lows[i] > highs[i - 2]:
            fvg_zones.append({"type": "bullish", "low": float(highs[i - 2]), "high": float(lows[i])})
            if closes[i - 1] > opens[i - 1] and closes[i - 2] < opens[i - 2]:
                order_blocks.append({"type": "demand_ob", "low": float(lows[i - 2]), "high": float(highs[i - 2])})
        elif highs[i] < lows[i - 2]:
            fvg_zones.append({"type": "bearish", "low": float(highs[i]), "high": float(lows[i - 2])})
            if closes[i - 1] < opens[i - 1] and closes[i - 2] > opens[i - 2]:
                order_blocks.append({"type": "supply_ob", "low": float(lows[i - 2]), "high": float(highs[i - 2])})

    sweeps: list[dict[str, Any]] = []
    for i in range(max(0, n - 10), n):
        for sh in swing_highs[-3:]:
            if sh["idx"] < i and highs[i] > sh["price"] and closes[i] < sh["price"]:
                sweeps.append({"type": "bearish_sweep", "level": sh["price"]})
        for sl in swing_lows[-3:]:
            if sl["idx"] < i and lows[i] < sl["price"] and closes[i] > sl["price"]:
                sweeps.append({"type": "bullish_sweep", "level": sl["price"]})

    # Fibonacci retracement on recent major swing range
    hi_ref = max((s["price"] for s in swing_highs[-5:]), default=float(highs.max()))
    lo_ref = min((s["price"] for s in swing_lows[-5:]), default=float(lows.min()))
    span = max(hi_ref - lo_ref, atr)
    fib = {
        "swing_high": round(hi_ref, 5),
        "swing_low": round(lo_ref, 5),
        "fib_382": round(hi_ref - 0.382 * span, 5),
        "fib_500": round(hi_ref - 0.500 * span, 5),
        "fib_618": round(hi_ref - 0.618 * span, 5),
    }

    score = 0.0
    if trend == "uptrend":
        score += 0.4
    elif trend == "downtrend":
        score -= 0.4
    if bos:
        score += 0.25 if bos["direction"] == "bullish" else -0.25
    if choch:
        score += 0.30 if choch["direction"] == "bullish" else -0.30
    if fvg_zones:
        score += 0.15 if fvg_zones[-1]["type"] == "bullish" else -0.15
    if sweeps:
        score += 0.15 if sweeps[-1]["type"] == "bullish_sweep" else -0.15

    return {
        "trend": trend,
        "support_levels": [round(s["price"], 5) for s in swing_lows[-3:]],
        "resistance_levels": [round(s["price"], 5) for s in swing_highs[-3:]],
        "bos": bos,
        "choch": choch,
        "fvg_zones": fvg_zones[-4:],
        "order_blocks": order_blocks[-4:],
        "liquidity_sweeps": sweeps[-3:],
        "fibonacci": fib,
        "structure_score": round(max(-1.0, min(1.0, score)), 4),
        "last_close": last_close,
    }


def _ml_features(ind: pd.DataFrame) -> pd.DataFrame:
    atr = ind["atr_14"].replace(0.0, np.nan).bfill().fillna(ind["close"] * 0.001)
    feat = pd.DataFrame(index=ind.index)
    feat["ret_1"] = ind["close"].pct_change(1).fillna(0.0)
    feat["ret_4"] = ind["close"].pct_change(4).fillna(0.0)
    feat["rsi_norm"] = (ind["rsi_14"] - 50.0) / 50.0
    feat["macd_hist_norm"] = (ind["macd_hist"] / atr).fillna(0.0)
    feat["ema_9_21"] = ((ind["ema_9"] - ind["ema_21"]) / atr).fillna(0.0)
    feat["ema_50_200"] = ((ind["ema_50"] - ind["ema_200"]) / atr).fillna(0.0)
    feat["vol_ratio"] = ind["vol_ratio"].clip(0.0, 5.0).fillna(1.0)
    feat["bb_pct_b"] = ind["bb_pct_b"].fillna(0.5)
    feat["bb_width"] = ind["bb_width"].clip(0.0, 0.2).fillna(0.0)
    feat["adx_norm"] = (ind["adx_14"] / 50.0).clip(0.0, 2.0).fillna(0.4)
    feat["di_diff"] = ((ind["plus_di"] - ind["minus_di"]) / 50.0).clip(-1.0, 1.0).fillna(0.0)
    return feat.replace([np.inf, -np.inf], 0.0).fillna(0.0)


def calibrated_xgb_probability(df: pd.DataFrame) -> float | None:
    """Train & evaluate calibrated XGBoost + RandomForest on historical window (strictly no lookahead) if enough bars exist."""
    if len(df) < 160:
        return None
    ind = compute_indicators(df)
    X = _ml_features(ind)
    future_ret = ind["close"].shift(-8) - ind["close"]
    y = (future_ret > 0).astype(int)

    train_end = len(df) - 10
    X_tr = X.iloc[40:train_end]
    y_tr = y.iloc[40:train_end]
    if len(np.unique(y_tr)) < 2 or len(X_tr) < 60:
        return None

    xgb = XGBClassifier(
        n_estimators=60,
        max_depth=3,
        learning_rate=0.06,
        subsample=0.8,
        colsample_bytree=0.8,
        eval_metric="logloss",
        random_state=42,
    )
    rf = RandomForestClassifier(n_estimators=60, max_depth=5, random_state=42)
    ens = VotingClassifier([("xgb", xgb), ("rf", rf)], voting="soft")
    cal = CalibratedClassifierCV(ens, method="sigmoid", cv=3)
    cal.fit(X_tr, y_tr)
    prob = float(cal.predict_proba(X.iloc[[-1]])[0, 1])
    return round(max(0.05, min(0.95, prob)), 4)


def generate_multi_asset_signal(
    symbol: str,
    bars_by_tf: dict[str, list[dict[str, Any]]],
    primary_tf: str = "H1",
    spread_pips: float = 1.0,
) -> dict[str, Any]:
    """Combine MTF indicators, SMC structure, Fibonacci, and calibrated XGBoost probability."""
    tf = primary_tf.upper() if primary_tf.upper() in bars_by_tf else next(iter(bars_by_tf))
    raw_primary = bars_by_tf[tf]
    closed_primary = raw_primary[:-1] if len(raw_primary) > 45 else raw_primary
    df = bars_to_df(closed_primary)
    if len(df) < 40:
        raise ValueError(f"Insufficient bars for {symbol} ({tf}).")

    ind = compute_indicators(df)
    last = ind.iloc[-1]
    atr = float(last["atr_14"])
    struct = analyze_smc_structure(df, atr)

    # Weighted multi-timeframe alignment across M5..D1 (closed bars)
    tf_weights = {"D1": 0.25, "H4": 0.25, "H1": 0.20, "M30": 0.12, "M15": 0.10, "M5": 0.08}
    tf_scores: dict[str, float] = {}
    weighted_sum = 0.0
    weight_total = 0.0
    for k, bars in bars_by_tf.items():
        if len(bars) >= 40:
            sub_df = bars_to_df(bars[:-1] if len(bars) > 45 else bars)
            sub_ind = compute_indicators(sub_df).iloc[-1]
            s = 0.35 if sub_ind["ema_9"] > sub_ind["ema_21"] else -0.35
            s += 0.25 if sub_ind["ema_50"] > sub_ind["ema_200"] else -0.25
            s += 0.25 if sub_ind["macd_hist"] > 0 else -0.25
            s += 0.15 if sub_ind["rsi_14"] > 52 else (-0.15 if sub_ind["rsi_14"] < 48 else 0.0)
            tf_scores[k] = round(s, 3)
            w = tf_weights.get(k, 0.10)
            weighted_sum += w * s
            weight_total += w

    mtf_bias = weighted_sum / weight_total if weight_total > 0 else 0.0
    ml_prob = calibrated_xgb_probability(df)
    ml_dir = (ml_prob - 0.5) * 2.0 if ml_prob is not None else 0.0

    # Fibonacci & Order Block confluence bonus
    entry = float(last["close"])
    fib = struct["fibonacci"]
    fib_bonus = 0.0
    if fib["fib_618"] <= entry <= fib["fib_382"]:
        fib_bonus = 0.10 if mtf_bias >= 0 else -0.10
    ob_bonus = 0.0
    if struct.get("order_blocks"):
        latest_ob = struct["order_blocks"][-1]
        ob_bonus = 0.10 if latest_ob["type"] == "demand_ob" else -0.10

    adx = float(last["adx_14"])
    di_bias = 0.08 if float(last["plus_di"]) > float(last["minus_di"]) else -0.08
    if adx < 16.0:
        di_bias *= 0.25

    composite = max(
        -1.0,
        min(
            1.0,
            0.40 * mtf_bias
            + 0.28 * struct["structure_score"]
            + 0.14 * (fib_bonus + ob_bonus)
            + di_bias
            + (0.20 * ml_dir if ml_prob is not None else 0.0),
        ),
    )
    # Dampen directional conviction in weak/choppy ADX regimes (< 16)
    if adx < 16.0 and abs(composite) < 0.30:
        composite *= 0.70

    cal_prob = round(min(0.92, max(0.50, 0.50 + 0.40 * abs(composite))), 4)
    if ml_prob is not None:
        dir_prob = ml_prob if composite >= 0 else (1.0 - ml_prob)
        cal_prob = round(0.55 * cal_prob + 0.45 * dir_prob, 4)

    direction = "BUY" if composite >= 0.22 else ("SELL" if composite <= -0.22 else "WAIT")
    suggested_side = "BUY" if composite >= 0 else "SELL"
    sl_ref_side = direction if direction in ("BUY", "SELL") else suggested_side

    if sl_ref_side == "BUY":
        sl = round(entry - max(atr * 1.4, entry * 0.0008), 5)
        tp = round(entry + (entry - sl) * 2.0, 5)
    else:
        sl = round(entry + max(atr * 1.4, entry * 0.0008), 5)
        tp = round(entry - (sl - entry) * 2.0, 5)
    rr = 2.0

    if direction == "WAIT":
        advice = (
            f"HOLD / WAIT: Mixed MTF/SMC confluence (lean {suggested_side}). "
            f"Key levels — Support: {struct['support_levels'][:1] or ['—']}, "
            f"Resistance: {struct['resistance_levels'][:1] or ['—']}. "
            f"Reference {suggested_side} SL={sl}, TP={tp} (1:2.0 R:R)."
        )
    else:
        advice = (
            f"{direction} setup ({struct['trend']}): "
            + (f"BOS {struct['bos']['direction']}, " if struct.get("bos") else "")
            + (f"CHoCH {struct['choch']['direction']}, " if struct.get("choch") else "")
            + f"RSI {float(last['rsi_14']):.1f}, ATR {atr:.5f}. Entry {round(entry, 5)}, SL {sl}, TP {tp} (1:2.0 R:R)."
        )

    volatility_regime = "high" if (atr / max(entry, 1e-9)) > 0.004 else "normal"
    return {
        "symbol": symbol.upper(),
        "asset_class": classify_asset(symbol),
        "timeframe": tf,
        "direction": direction,
        "suggested_side": suggested_side,
        "entry_price": round(entry, 5),
        "stop_loss": sl,
        "take_profit": tp,
        "rr_ratio": rr,
        "calibrated_probability": cal_prob,
        "ml_probability": ml_prob,
        "strategy": "MTF + SMC + Calibrated XGBoost/RF",
        "advice": advice,
        "spread_pips": spread_pips,
        "market_structure": struct,
        "indicators": {
            "rsi_14": round(float(last["rsi_14"]), 2),
            "macd_hist": round(float(last["macd_hist"]), 6),
            "ema_9": round(float(last["ema_9"]), 5),
            "ema_21": round(float(last["ema_21"]), 5),
            "ema_50": round(float(last["ema_50"]), 5),
            "ema_200": round(float(last["ema_200"]), 5),
            "atr_14": round(atr, 5),
            "adx_14": round(adx, 2),
            "bb_upper": round(float(last["bb_upper"]), 5),
            "bb_lower": round(float(last["bb_lower"]), 5),
            "bb_pct_b": round(float(last["bb_pct_b"]), 3),
            "vol_ratio": round(float(last["vol_ratio"]), 2),
            "volatility_regime": volatility_regime,
            "mtf_scores": tf_scores,
        },
    }


def deep_scan_all_pairs(
    market_data: dict[str, dict[str, Any]],
    primary_tf: str = "H1",
) -> list[dict[str, Any]]:
    """Run deep MTF + SMC + ML analysis across every available symbol and rank by calibrated conviction."""
    results: list[dict[str, Any]] = []
    for sym, sym_data in market_data.items():
        bars_by_tf = sym_data.get("bars") if isinstance(sym_data, dict) else None
        if not bars_by_tf:
            continue
        spec = sym_data.get("spec") or {}
        tick = sym_data.get("tick") or {}
        spread = float(spec.get("spread_pips") or tick.get("spread_pips") or 1.2)
        try:
            sig = generate_multi_asset_signal(sym, bars_by_tf, primary_tf=primary_tf, spread_pips=spread)
            sig["spec"] = spec
            results.append(sig)
        except Exception:
            continue
    results.sort(
        key=lambda item: (1 if item["direction"] in ("BUY", "SELL") else 0, float(item["calibrated_probability"])),
        reverse=True,
    )
    return results
