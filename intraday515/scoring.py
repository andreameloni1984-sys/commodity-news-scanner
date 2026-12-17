"""Punteggio di qualità tecnica 0–100. NON è una probabilità di vincita."""
from __future__ import annotations


def _clip(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def score_setup(s, p) -> tuple[int, dict[str, float]]:
    v = s.values
    d = 1 if s.direction == "LONG" else -1 if s.direction == "SHORT" else 0
    comp: dict[str, float] = {}
    if d == 0:
        return 0, {"trend_15m": 0.0}
    atr15, atr = v["atr_15m"] or 1e-12, v["atr"] or 1e-12

    # Direzione trend 15m (20)
    sep = d * (v["ema20_15m"] - v["ema50_15m"]) / atr15
    slope = d * (v["ema50_15m"] - v["ema50_15m_4"]) / atr15
    comp["trend_15m"] = 10 + 5 * _clip(sep / 1.0) + 5 * _clip(slope / 0.5)

    # Allineamento EMA 5m (15)
    comp["allineamento_ema"] = (7 * (d * (v["ema9"] - v["ema21"]) > 0)
                                + 4 * (d * (v["ema21"] - v["ema50"]) > 0)
                                + 4 * (d * (v["close"] - v["ema50"]) > 0))

    # Posizione VWAP (15): lato giusto, ma non troppo estesa
    dist = d * (v["close"] - v["vwap"]) / atr
    ext = 7.0 if 0 < dist <= 1.5 else 7 * _clip((3.0 - dist) / 1.5) if dist > 1.5 else 0.0
    comp["vwap"] = (8 if dist > 0 else 0) + ext

    # Momentum RSI (10)
    band = p.rsi_long if d > 0 else p.rsi_short
    center = (band[0] + band[1]) / 2
    half = (band[1] - band[0]) / 2
    in_band = band[0] <= v["rsi"] <= band[1]
    comp["rsi"] = (6 if in_band else 0) + (4 * _clip(1 - abs(v["rsi"] - center) / half) if in_band else 0)

    # Volatilità ATR (15)
    r = atr / v["atr_median"] if v.get("atr_median") else 1.0
    if r < 0.6:
        vol = 0.0
    elif r < 0.9:
        vol = 5 + 10 * (r - 0.6) / 0.3
    elif r <= 2.0:
        vol = 15.0
    elif r <= 3.0:
        vol = 15 - 10 * (r - 2.0)
    else:
        vol = 0.0  # probabile spike da notizia
    comp["volatilita_atr"] = vol

    # Qualità del pattern (15)
    cpos = v["close_pos"] if d > 0 else 1 - v["close_pos"]
    comp["pattern"] = (5 * s.conditions["ritracciamento"]
                       + 4 * s.conditions["candela_conferma"]
                       + 3 * _clip(v["body_ratio"] / 0.6)
                       + 3 * _clip((cpos - 0.5) / 0.35))

    # Spread e costi (10)
    comp["costi"] = 10 * _clip(1 - v.get("cost_ratio", 1.0) / p.max_cost_tp1_ratio)

    total = int(round(sum(comp.values())))
    return max(0, min(100, total)), {k: round(x, 1) for k, x in comp.items()}
