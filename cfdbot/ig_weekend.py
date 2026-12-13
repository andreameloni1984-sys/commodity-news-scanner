"""Analisi di sola lettura sui mercati weekend IG (dati del conto demo).

Non apre né chiude ordini. Risultati reali sul weekend: nessuno, il bot non opera su questi codici.
Due misure:
  * orario: spread (ask − bid), ampiezza della candela e variazione da venerdì a domenica,
    confrontati tra ore di sabato e domenica e ore feriali dello stesso codice;
  * giornaliero: la regola del bot applicata alle barre giornaliere (backtest, non un risultato di conto).
"""
from __future__ import annotations

import statistics
import sys
from collections import Counter
from dataclasses import replace
from datetime import datetime

import requests

from . import backtest
from .data import Bars
from .ig_client import IGAPIError, IGConfigError, load_config
from .ig_exec import IGExec, _stamp, to_bars
from .instruments import Instrument

# (nome, epic, divisore del prezzo giornaliero, spread in unità di prezzo letto dall'app)
WEEKEND = (
    ("Oro weekend", "IX.D.SUNGOLD.CEB.IP", 1.0, 6.0),
    ("Nasdaq weekend", "IX.D.SUNNAS.IEB.IP", 1.0, 40.0),
    ("Petrolio weekend", "IX.D.SUNCL.UEB.IP", 100.0, 0.30),   # quotato in centesimi
    ("Dow Jones weekend (Wall Street Cash)", "IX.D.SUNDOW.IEB.IP", 1.0, 55.0),
)
HISTORY_BARS = 260
HOURLY_BARS = 1000


def scale(bars: Bars, divisor: float) -> Bars:
    """Porta i prezzi nell'unità del mercato (es. centesimi -> dollari)."""
    if divisor == 1.0:
        return bars
    return replace(bars, open=[x / divisor for x in bars.open], high=[x / divisor for x in bars.high],
                   low=[x / divisor for x in bars.low], close=[x / divisor for x in bars.close])


def _instrument(name: str, epic: str, spread: float) -> Instrument:
    return Instrument(key=epic, name=name, yahoo=epic, t212=epic, spread=spread, decimals=2)


def _quote(side) -> tuple[float, float] | None:
    if not isinstance(side, dict):
        return None
    bid, ask = side.get("bid"), side.get("ask")
    if bid is None or ask is None:
        return None
    return float(bid), float(ask)


def hourly_rows(prices: list[dict]) -> list[tuple]:
    """Candele orarie IG: (orario, bid/ask di apertura, massimo, minimo, chiusura), in ordine di tempo."""
    rows = []
    for p in prices:
        when = _stamp(p.get("snapshotTimeUTC") or p.get("snapshotTime") or "")
        quotes = [_quote(p.get(k)) for k in ("openPrice", "highPrice", "lowPrice", "closePrice")]
        if when is None or any(q is None for q in quotes):
            continue
        rows.append((when, *quotes))
    rows.sort(key=lambda r: r[0])
    return rows


def _mid(q: tuple[float, float]) -> float:
    return (q[0] + q[1]) / 2


def hourly_stats(rows: list[tuple]) -> dict:
    """Spread, ampiezza e variazione del weekend, separati tra sabato/domenica e giorni feriali."""
    weekend, weekday = [], []
    for when, open_q, high_q, low_q, close_q in rows:
        close_mid = _mid(close_q)
        spread_pct = (close_q[1] - close_q[0]) / close_mid
        range_pct = (_mid(high_q) - _mid(low_q)) / close_mid
        (weekend if when.weekday() >= 5 else weekday).append((spread_pct, range_pct))
    last_fri, last_sun = {}, {}
    for when, _, _, _, close_q in rows:
        week = when.isocalendar()[:2]
        if when.weekday() == 4:
            last_fri[week] = _mid(close_q)
        elif when.weekday() == 6:
            last_sun[week] = _mid(close_q)
    moves = [abs(last_sun[w] - last_fri[w]) / last_fri[w] for w in last_fri if w in last_sun]
    return {
        "ore_weekend": len(weekend), "ore_feriali": len(weekday),
        "spread_weekend": statistics.median(s for s, _ in weekend) if weekend else None,
        "spread_feriali": statistics.median(s for s, _ in weekday) if weekday else None,
        "range_weekend": statistics.median(r for _, r in weekend) if weekend else None,
        "range_feriali": statistics.median(r for _, r in weekday) if weekday else None,
        "settimane": len(moves),
        "movimento_ven_dom": statistics.mean(moves) if moves else None,
    }


def _pct(x) -> str:
    return "n.d." if x is None else f"{x * 100:.3f}%"


def run(env=None, http=None) -> str:
    client = IGExec(load_config(env), http=http)
    client.login()
    out = ["Weekend IG (solo lettura). Nessun risultato reale: il bot non opera su questi codici.", "",
           f"ANALISI ORARIA (ultime {HOURLY_BARS} ore per codice; mediane, spread e ampiezza in % del prezzo)"]
    allowance = None
    for name, epic, _, _ in WEEKEND:
        prices, allowance = client.hourly_prices(epic, HOURLY_BARS)
        s = hourly_stats(hourly_rows(prices))
        out.append(f"{name}: ore weekend {s['ore_weekend']}, ore feriali {s['ore_feriali']}")
        out.append(f"   spread  weekend {_pct(s['spread_weekend'])} · feriali {_pct(s['spread_feriali'])}")
        out.append(f"   ampiezza oraria weekend {_pct(s['range_weekend'])} · feriali {_pct(s['range_feriali'])}")
        out.append(f"   variazione venerdì→domenica (media, {s['settimane']} settimane): {_pct(s['movimento_ven_dom'])}")
    out.append(f"allowance dati storici residua: {allowance}")
    return "\n".join(out)


def run_giornaliero(env=None, http=None) -> str:
    client = IGExec(load_config(env), http=http)
    client.login()
    out = [f"BACKTEST GIORNALIERO (ultime {HISTORY_BARS} barre; la regola del bot, non un risultato di conto)"]
    for name, epic, divisor, spread in WEEKEND:
        prices, _ = client.daily_prices(epic, HISTORY_BARS)
        bars = scale(to_bars(epic, prices), divisor)
        if not len(bars):
            out.append(f"{name}: nessuna barra")
            continue
        giorni = Counter(t.strftime("%a") for t in bars.time)
        netto = backtest.run(_instrument(name, epic, spread), bars)
        lordo = backtest.run(_instrument(name, epic, 0.0), bars)
        out.append(f"{name}: {len(bars)} barre dal {bars.time[0]:%Y-%m-%d} al {bars.time[-1]:%Y-%m-%d} · giorni {dict(giorni)}")
        out.append(f"   netto (spread {spread}): {backtest.summary(netto)}")
        out.append(f"   lordo (senza costi):    {backtest.summary(lordo)}")
    return "\n".join(out)


if __name__ == "__main__":
    try:
        print(run_giornaliero() if "--giornaliero" in sys.argv else run())
    except (IGConfigError, IGAPIError, requests.RequestException) as exc:
        print(f"IG weekend fallito: {exc.__class__.__name__}: {exc}", file=sys.stderr)
        sys.exit(1)
