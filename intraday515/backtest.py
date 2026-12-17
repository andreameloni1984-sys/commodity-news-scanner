"""Backtest INTRADAY 5–15 su candele 5m/15m con costi, slippage e limiti giornalieri.

Ipotesi prudenti (da tenere presenti leggendo i numeri):
* ingresso con ordine stop sulla candela 5m successiva alla conferma; se apre già oltre
  l'ingresso il riempimento avviene all'apertura (peggiore), se è oltre la soglia anti-inseguimento
  l'operazione viene saltata;
* nella stessa candela, se stop e target sono entrambi raggiungibili vince lo stop;
* nella candela di ingresso il target conta solo se la chiusura lo ha superato;
* uscita a tempo dopo 15 minuti (3 candele 5m) alla chiusura;
* il filtro notizie NON è applicato (manca lo storico del calendario): i risultati reali con
  il filtro attivo possono differire;
* l'ingresso fine a 1 minuto non è simulato (Yahoo fornisce 1m solo per 7 giorni).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .config import Instrument, Settings
from .data import Candles
from .risk import ROME
from .strategy import build_15m, build_5m, evaluate_at

SLOTS = (("08:00", "10:30"), ("10:30", "14:30"), ("14:30", "17:30"), ("17:30", "19:00"), ("19:00", "21:00"))


@dataclass
class SimTrade:
    key: str
    family: str
    corr_group: str | None
    direction: str
    score: int
    fill_time: datetime
    exit_time: datetime
    r: float            # risultato netto in R
    gross_r: float
    exit_reason: str


def _slot(t: datetime) -> str:
    hm = t.astimezone(ROME).strftime("%H:%M")
    for a, b in SLOTS:
        if a <= hm < b:
            return f"{a}–{b}"
    return "fuori fascia"


def simulate_instrument(inst: Instrument, c15: Candles, c5: Candles, settings: Settings,
                        slippage_atr: float = 0.05) -> list[SimTrade]:
    p = settings.strategy
    f5, t15 = build_5m(c5, inst, p), build_15m(c15, p)
    step = timedelta(minutes=5)
    hold = max(1, p.time_stop_minutes // 5)
    trades: list[SimTrade] = []
    j = 150
    n = len(c5)
    while j < n - 1:
        close_time = c5.time[j] + step
        i15 = c15.index_closed_by(close_time) - 1
        s = evaluate_at(inst, f5, t15, j, i15, p)
        if s is None or not s.is_signal or c5.time[j + 1] != close_time:
            j += 1
            continue
        d = 1 if s.direction == "LONG" else -1
        k = j + 1
        atr, E, R = s.values["atr"], s.entry, s.risk
        if not ((d > 0 and c5.high[k] >= E) or (d < 0 and c5.low[k] <= E)):
            j += 1
            continue
        if d * (c5.open[k] - E) > p.max_chase_atr * atr:
            j += 1
            continue
        fill = E if d * (c5.open[k] - E) <= 0 else c5.open[k]
        fill += d * slippage_atr * atr
        stop, tp1, tp2 = s.stop, fill + d * p.tp1_r * R, fill + d * p.tp2_r * R
        pos, realized, reason, last = 1.0, 0.0, "tempo", k
        took_tp1 = False
        for b in range(k, min(n, k + hold)):
            if b > k and c5.time[b] - c5.time[b - 1] > step:
                break  # buco nei dati (chiusura del mercato): esci all'ultima chiusura nota
            last = b
            hi, lo, cl = c5.high[b], c5.low[b], c5.close[b]
            adverse = lo if d > 0 else hi
            favorable = (cl if b == k else hi) if d > 0 else (cl if b == k else lo)
            if d * (adverse - stop) <= 0:
                realized += pos * d * (stop - fill) / R
                pos, reason = 0.0, ("stop" if not took_tp1 else "pareggio/stop dopo TP1")
                break
            if not took_tp1 and d * (favorable - tp1) >= 0:
                realized += p.partial_tp1 * p.tp1_r
                pos -= p.partial_tp1
                took_tp1 = True
                if p.breakeven_after_tp1:
                    stop = fill
            if took_tp1 and d * (favorable - tp2) >= 0:
                realized += pos * p.tp2_r
                pos, reason = 0.0, "TP2"
                break
        if pos > 0:
            realized += pos * d * (c5.close[last] - fill) / R
            if took_tp1 and reason == "tempo":
                reason = "TP1 + tempo"
        cost_r = (inst.spread + inst.commission) / R + slippage_atr * atr / R  # uscita: slippage
        trades.append(SimTrade(inst.key, inst.family, inst.corr_group, s.direction, s.score,
                               c5.time[k], c5.time[last] + step, realized - cost_r, realized, reason))
        j = last + 1   # niente nuovo segnale sullo stesso strumento finché la posizione è aperta
    return trades


def apply_portfolio_rules(trades: list[SimTrade], settings: Settings) -> list[SimTrade]:
    """Una posizione alla volta, max 3 al giorno, stop dopo 2 perdite o -0,75%."""
    rp = settings.risk
    taken: list[SimTrade] = []
    busy_until = None
    day, count, losses, pnl = None, 0, 0, 0.0
    for t in sorted(trades, key=lambda t: (t.fill_time, -t.score)):
        d = t.fill_time.astimezone(ROME).date()
        if d != day:
            day, count, losses, pnl = d, 0, 0, 0.0
        if busy_until and t.fill_time < busy_until:
            continue
        if count >= rp.max_trades_per_day or losses >= rp.max_consecutive_losses or pnl <= rp.daily_stop_pct:
            continue
        taken.append(t)
        busy_until = t.exit_time
        count += 1
        pnl += t.r * rp.risk_pct
        losses = losses + 1 if t.r < 0 else 0
    return taken


def stats(trades: list[SimTrade], risk_pct: float = 0.25) -> dict:
    n = len(trades)
    if not n:
        return {"operazioni": 0}
    rs = [t.r for t in trades]
    wins = [r for r in rs if r > 0]
    losses = [r for r in rs if r <= 0]
    eq = peak = dd = 0.0
    for r in rs:
        eq += r
        peak = max(peak, eq)
        dd = min(dd, eq - peak)
    gl = -sum(losses)
    return {
        "operazioni": n,
        "vincenti_%": round(100 * len(wins) / n, 1),
        "aspettativa_R": round(sum(rs) / n, 3),
        "totale_R": round(sum(rs), 2),
        "profit_factor": round(sum(wins) / gl, 2) if gl > 0 else None,
        "max_drawdown_R": round(dd, 2),
        "max_drawdown_%": round(dd * risk_pct, 2),
        "rendimento_%": round(sum(rs) * risk_pct, 2),
    }


def breakdown(trades: list[SimTrade], key, risk_pct: float) -> dict[str, dict]:
    groups: dict[str, list[SimTrade]] = {}
    for t in trades:
        groups.setdefault(key(t), []).append(t)
    return {k: stats(v, risk_pct) for k, v in sorted(groups.items())}


def run(settings: Settings, history: dict[str, dict[str, Candles]]) -> dict:
    all_trades: list[SimTrade] = []
    for inst in settings.universe:
        sets = history.get(inst.key)
        if not sets:
            continue
        all_trades += simulate_instrument(inst, sets["15m"], sets["5m"], settings)
    rp = settings.risk.risk_pct
    portfolio = apply_portfolio_rules(all_trades, settings)
    return {
        "tutti_i_segnali": stats(all_trades, rp),
        "per_strumento": breakdown(all_trades, lambda t: t.key, rp),
        "per_famiglia": breakdown(all_trades, lambda t: t.family, rp),
        "per_fascia_oraria": breakdown(all_trades, lambda t: _slot(t.fill_time), rp),
        "per_punteggio": breakdown(all_trades, lambda t: "85-100" if t.score >= 85 else "75-84", rp),
        "portafoglio_con_limiti": stats(portfolio, rp),
        "trades": all_trades,
        "portfolio_trades": portfolio,
    }
