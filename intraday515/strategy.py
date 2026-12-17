"""Regole INTRADAY 5–15: direzione 15m, configurazione 5m, ingresso 1m.

evaluate_at() lavora su serie precalcolate e su un indice di candela, così la stessa
funzione serve alla scansione in tempo reale e al backtest (che non vede il futuro).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from . import indicators as ind
from .config import Instrument, StrategyParams
from .data import Candles
from .scoring import score_setup


@dataclass
class Features:
    candles: Candles
    ema_fast: list
    ema_slow: list
    ema_trend: list
    rsi: list
    atr: list
    vwap: list
    atr_median: list      # mediana mobile dell'ATR (riferimento di volatilità)
    vol_ratio: list       # volume recente / volume tipico (None se non significativo)


@dataclass
class Trend15:
    candles: Candles
    ema_fast: list
    ema_slow: list
    atr: list


def build_5m(c: Candles, inst: Instrument, p: StrategyParams, median_window: int = 200) -> Features:
    atr = ind.atr(c.high, c.low, c.close, p.atr_period)
    med: list = [None] * len(c)
    for i in range(len(c)):
        if atr[i] is None:
            continue
        if i % 6 == 0 or i == len(c) - 1 or med[i - 1] is None:
            med[i] = ind.median(atr[max(0, i - median_window):i + 1])
        else:
            med[i] = med[i - 1]
    use_volume = inst.has_real_volume and sum(c.volume[-50:]) > 0
    vol_ratio: list = [None] * len(c)
    if use_volume:
        for i in range(30, len(c)):
            recent = sum(c.volume[i - 5:i + 1])
            typical = ind.median([sum(c.volume[k - 5:k + 1]) for k in range(max(5, i - 150), i + 1, 6)])
            vol_ratio[i] = recent / typical if typical else None
    return Features(
        candles=c,
        ema_fast=ind.ema(c.close, p.ema_fast),
        ema_slow=ind.ema(c.close, p.ema_slow),
        ema_trend=ind.ema(c.close, p.ema_trend),
        rsi=ind.rsi(c.close, p.rsi_period),
        atr=atr,
        vwap=ind.vwap(c.time, c.high, c.low, c.close, c.volume, inst.vwap_anchor, use_volume),
        atr_median=med,
        vol_ratio=vol_ratio,
    )


def build_15m(c: Candles, p: StrategyParams) -> Trend15:
    return Trend15(c, ind.ema(c.close, p.trend15_fast), ind.ema(c.close, p.trend15_slow),
                   ind.atr(c.high, c.low, c.close, p.atr_period))


@dataclass
class Setup:
    instrument: Instrument
    time: datetime                      # chiusura della candela 5m di conferma
    direction: str                      # LONG | SHORT | NEUTRALE
    conditions: dict[str, bool]
    values: dict[str, float | None]
    score: int = 0
    components: dict[str, float] = field(default_factory=dict)
    entry: float | None = None
    stop: float | None = None
    tp1: float | None = None
    tp2: float | None = None
    risk: float | None = None
    rejections: list[str] = field(default_factory=list)
    entry_status: str = "IN_ATTESA"     # IN_ATTESA (ordine stop) | ATTIVATO | INSEGUIMENTO | SCADUTO
    valid_until: datetime | None = None
    min_score: int = 75

    @property
    def rules_ok(self) -> bool:
        return self.direction != "NEUTRALE" and all(self.conditions.values())

    @property
    def grade(self) -> str:
        return grade(self.score) if self.rules_ok else ("OSSERVAZIONE" if self.score >= 65 else "NESSUN SEGNALE")

    @property
    def is_signal(self) -> bool:
        return self.rules_ok and not self.rejections and self.score >= self.min_score \
            and self.entry_status in ("IN_ATTESA", "ATTIVATO")


def grade(score: int, p: StrategyParams | None = None) -> str:
    p = p or StrategyParams()
    if score >= p.score_priority:
        return "PRIORITARIO"
    if score >= p.score_valid:
        return "VALIDO"
    if score >= p.score_observe:
        return "OSSERVAZIONE"
    return "NESSUN SEGNALE"


def levels(entry: float, atr: float, d: int, p: StrategyParams, structural: float | None = None):
    """S = E ∓ 1,2·ATR (oltre l'estremo strutturale se serve); R = |E − S|; TP1 = E ± 1,5R; TP2 = E ± 2R."""
    stop = entry - d * p.sl_atr * atr
    if structural is not None:
        struct_stop = structural - d * p.structural_buffer_atr * atr
        stop = min(stop, struct_stop) if d > 0 else max(stop, struct_stop)
    r = abs(entry - stop)
    return entry, stop, entry + d * p.tp1_r * r, entry + d * p.tp2_r * r


def _pullback(f: Features, j: int, d: int, p: StrategyParams):
    """Ritracciamento verso EMA9/EMA21/VWAP nelle ultime candele. Ritorna (toccato, estremo, livello)."""
    c = f.candles
    atr = f.atr[j]
    tol = p.pullback_tolerance_atr * atr
    touched, level_name = False, None
    lo = max(0, j - p.pullback_lookback + 1)
    for k in range(lo, j + 1):
        for name, series in (("EMA9", f.ema_fast), ("EMA21", f.ema_slow), ("VWAP", f.vwap)):
            lvl = series[k]
            if lvl is None:
                continue
            if d > 0 and c.low[k] <= lvl + tol and c.close[k] >= lvl - 2 * tol:
                touched, level_name = True, name
            if d < 0 and c.high[k] >= lvl - tol and c.close[k] <= lvl + 2 * tol:
                touched, level_name = True, name
    extreme = min(c.low[lo:j + 1]) if d > 0 else max(c.high[lo:j + 1])
    return touched, extreme, level_name


def evaluate_at(inst: Instrument, f: Features, t15: Trend15, j: int, i15: int, p: StrategyParams) -> Setup | None:
    """Valuta la candela 5m di indice j (chiusa) con l'ultima 15m chiusa i15."""
    c = f.candles
    need = (f.ema_trend[j], f.rsi[j], f.atr[j], f.vwap[j], f.ema_fast[j], f.ema_slow[j])
    if i15 < 4 or j < p.pullback_lookback or any(v is None for v in need):
        return None
    e15f, e15s, atr15 = t15.ema_fast[i15], t15.ema_slow[i15], t15.atr[i15]
    if None in (e15f, e15s, atr15) or t15.ema_slow[i15 - 4] is None:
        return None
    step = timedelta(seconds=300)
    close_time = c.time[j] + step
    d = 1 if e15f > e15s else -1 if e15f < e15s else 0
    direction = "LONG" if d > 0 else "SHORT" if d < 0 else "NEUTRALE"
    close, atr = c.close[j], f.atr[j]
    rsi = f.rsi[j]
    touched, extreme, level = _pullback(f, j, d or 1, p)
    rng = c.high[j] - c.low[j]
    if d >= 0:
        rsi_ok = p.rsi_long[0] <= rsi <= p.rsi_long[1]
        candle_ok = c.close[j] > c.open[j] and c.close[j] >= f.ema_slow[j]
    else:
        rsi_ok = p.rsi_short[0] <= rsi <= p.rsi_short[1]
        candle_ok = c.close[j] < c.open[j] and c.close[j] <= f.ema_slow[j]
    conditions = {
        "trend_15m": d != 0,
        "vwap": (close > f.vwap[j]) if d > 0 else (close < f.vwap[j]),
        "ema_5m": (f.ema_fast[j] > f.ema_slow[j]) if d > 0 else (f.ema_fast[j] < f.ema_slow[j]),
        "rsi": rsi_ok,
        "ritracciamento": touched,
        "candela_conferma": candle_ok,
    }
    values = {
        "close": close, "ema20_15m": e15f, "ema50_15m": e15s, "atr_15m": atr15,
        "ema50_15m_4": t15.ema_slow[i15 - 4], "ema9": f.ema_fast[j], "ema21": f.ema_slow[j],
        "ema50": f.ema_trend[j], "vwap": f.vwap[j], "rsi": rsi, "atr": atr,
        "atr_median": f.atr_median[j], "vol_ratio": f.vol_ratio[j],
        "body_ratio": abs(c.close[j] - c.open[j]) / rng if rng > 0 else 0.0,
        "close_pos": (c.close[j] - c.low[j]) / rng if rng > 0 else 0.5,
        "pullback_extreme": extreme,
    }
    s = Setup(inst, close_time, direction, conditions, values, min_score=p.score_valid)
    s.values["pullback_level"] = level  # type: ignore[assignment]

    # Livelli: ingresso alla rottura del massimo/minimo della candela di conferma.
    dd = d or 1
    buf = p.entry_buffer_atr * atr
    entry = c.high[j] + buf if dd > 0 else c.low[j] - buf
    s.entry, s.stop, s.tp1, s.tp2 = levels(entry, atr, dd, p, extreme)
    risk = s.risk = abs(entry - s.stop)
    s.valid_until = close_time + timedelta(minutes=p.entry_valid_minutes)

    # Filtri di esclusione
    cost = inst.spread + inst.commission
    cost_ratio = cost / (p.tp1_r * risk) if risk > 0 else 1.0
    s.values["cost_ratio"] = cost_ratio
    if risk > p.max_risk_atr * atr:
        s.rejections.append(f"stop strutturale troppo lontano ({risk / atr:.1f} ATR)")
    if cost_ratio > p.max_cost_tp1_ratio:
        s.rejections.append(f"costi {cost_ratio:.0%} del profitto a TP1 (max {p.max_cost_tp1_ratio:.0%})")
    if inst.spread > p.max_spread_atr * atr:
        s.rejections.append("spread eccessivo rispetto all'ATR")
    if close > 0 and atr / close * 100 < inst.min_atr_pct:
        s.rejections.append("volatilità troppo bassa")
    if f.atr_median[j] and atr / f.atr_median[j] < p.min_atr_ratio:
        s.rejections.append("ATR sotto il livello tipico: mercato fermo")
    if f.vol_ratio[j] is not None and f.vol_ratio[j] < p.min_volume_ratio:
        s.rejections.append("liquidità insufficiente (volume basso)")

    s.score, s.components = score_setup(s, p)
    return s


def check_trigger(s: Setup, c1: Candles | None, now: datetime, p: StrategyParams, last_price: float | None) -> None:
    """Aggiorna lo stato dell'ingresso con le candele a 1 minuto dopo la conferma."""
    d = 1 if s.direction == "LONG" else -1
    atr = s.values["atr"] or 0.0
    triggered = False
    if c1 is not None:
        for k in range(c1.index_closed_by(s.time), len(c1)):
            if c1.time[k] < s.time:
                continue
            if (d > 0 and c1.high[k] >= s.entry) or (d < 0 and c1.low[k] <= s.entry):
                triggered = True
                break
    price = last_price if last_price is not None else (c1.close[-1] if c1 is not None and len(c1) else None)
    if price is not None and d * (price - s.entry) > p.max_chase_atr * atr:
        s.entry_status = "INSEGUIMENTO"
    elif triggered:
        s.entry_status = "ATTIVATO"
    elif s.valid_until and now > s.valid_until:
        s.entry_status = "SCADUTO"
    else:
        s.entry_status = "IN_ATTESA"
    s.values["last_price"] = price
