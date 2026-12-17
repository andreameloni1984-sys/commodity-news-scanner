"""Indicatori in puro Python, calcolati come serie (una voce per candela).

Le serie restituiscono None finché il periodo non è disponibile, così l'indice i
corrisponde sempre alla candela i e il backtest non guarda nel futuro.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo


def ema(values: list[float], period: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    if len(values) < period:
        return out
    k = 2.0 / (period + 1.0)
    cur = sum(values[:period]) / period
    out[period - 1] = cur
    for i in range(period, len(values)):
        cur = values[i] * k + cur * (1.0 - k)
        out[i] = cur
    return out


def rsi(values: list[float], period: int = 14) -> list[float | None]:
    """RSI di Wilder."""
    out: list[float | None] = [None] * len(values)
    if len(values) <= period:
        return out
    gains = losses = 0.0
    for i in range(1, period + 1):
        d = values[i] - values[i - 1]
        gains += max(d, 0.0)
        losses += max(-d, 0.0)
    ag, al = gains / period, losses / period

    def _val(g, l):
        if l == 0:
            return 100.0 if g > 0 else 50.0
        return 100.0 - 100.0 / (1.0 + g / l)

    out[period] = _val(ag, al)
    for i in range(period + 1, len(values)):
        d = values[i] - values[i - 1]
        ag = (ag * (period - 1) + max(d, 0.0)) / period
        al = (al * (period - 1) + max(-d, 0.0)) / period
        out[i] = _val(ag, al)
    return out


def atr(high: list[float], low: list[float], close: list[float], period: int = 14) -> list[float | None]:
    """ATR di Wilder."""
    n = len(close)
    out: list[float | None] = [None] * n
    if n <= period:
        return out
    trs = [high[0] - low[0]] + [
        max(high[i] - low[i], abs(high[i] - close[i - 1]), abs(low[i] - close[i - 1])) for i in range(1, n)
    ]
    cur = sum(trs[1:period + 1]) / period
    out[period] = cur
    for i in range(period + 1, n):
        cur = (cur * (period - 1) + trs[i]) / period
        out[i] = cur
    return out


def session_key(t: datetime, anchor: str) -> str:
    """Chiave della sessione per l'ancoraggio della VWAP.

    utc   = giornata 00:00 UTC (cripto);
    xetra = giornata di Francoforte (DAX);
    cme   = sessione futures/forex che riparte alle 18:00 di New York.
    È un'approssimazione coerente con la fonte dati, non la VWAP ufficiale di ogni broker.
    """
    if anchor == "utc":
        return t.astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%d")
    if anchor == "xetra":
        return t.astimezone(ZoneInfo("Europe/Berlin")).strftime("%Y-%m-%d")
    ny = t.astimezone(ZoneInfo("America/New_York"))
    return (ny + timedelta(hours=6)).strftime("%Y-%m-%d")


def vwap(times, high, low, close, volume, anchor: str, use_volume: bool = True) -> list[float | None]:
    """VWAP di sessione sul prezzo tipico. Senza volume affidabile ogni candela pesa uguale
    (VWAP «a tempo»): va letta come media di sessione, non come prezzo medio del mercato."""
    out: list[float | None] = [None] * len(close)
    cur_key = None
    pv = wsum = 0.0
    for i in range(len(close)):
        key = session_key(times[i], anchor)
        if key != cur_key:
            cur_key, pv, wsum = key, 0.0, 0.0
        w = 1.0 if not use_volume else float(volume[i] or 0.0)
        if w > 0:
            pv += (high[i] + low[i] + close[i]) / 3.0 * w
            wsum += w
        out[i] = pv / wsum if wsum > 0 else None
    return out


def median(values) -> float | None:
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return None
    m = len(vals) // 2
    return vals[m] if len(vals) % 2 else (vals[m - 1] + vals[m]) / 2.0
