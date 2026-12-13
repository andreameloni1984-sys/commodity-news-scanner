"""Statistica di sola lettura sui mercati weekend IG (storico giornaliero del conto demo).

Non apre né chiude ordini. Risultati reali sul weekend: nessuno, il bot non opera su questi codici.
Quello che si misura è la regola del bot applicata allo storico: è un backtest, non un risultato di conto.
Costi: lo spread è quello letto dall'app in un singolo momento; il lordo è senza costi.
"""
from __future__ import annotations

import sys
from collections import Counter
from dataclasses import replace

from . import backtest
from .data import Bars
from .ig_exec import IGExec, to_bars
from .ig_client import IGAPIError, IGConfigError, load_config
from .instruments import Instrument

import requests

# (nome, epic, divisore del prezzo, spread in unità di prezzo letto dall'app)
WEEKEND = (
    ("Oro weekend", "IX.D.SUNGOLD.CEB.IP", 1.0, 6.0),
    ("Nasdaq weekend", "IX.D.SUNNAS.IEB.IP", 1.0, 40.0),
    ("Petrolio weekend", "IX.D.SUNCL.UEB.IP", 100.0, 0.30),   # quotato in centesimi
    ("Dow Jones weekend (Wall Street Cash)", "IX.D.SUNDOW.IEB.IP", 1.0, 55.0),
)
HISTORY_BARS = 260


def scale(bars: Bars, divisor: float) -> Bars:
    """Porta i prezzi nell'unità del mercato (es. centesimi -> dollari)."""
    if divisor == 1.0:
        return bars
    return replace(bars, open=[x / divisor for x in bars.open], high=[x / divisor for x in bars.high],
                   low=[x / divisor for x in bars.low], close=[x / divisor for x in bars.close])


def _instrument(name: str, epic: str, spread: float) -> Instrument:
    return Instrument(key=epic, name=name, yahoo=epic, t212=epic, spread=spread, decimals=2)


def run(env=None, http=None) -> str:
    client = IGExec(load_config(env), http=http)
    client.login()
    out = ["Weekend IG, storico giornaliero (solo lettura). Nessun risultato reale: il bot non opera su questi codici."]
    for name, epic, divisor, spread in WEEKEND:
        prices, _ = client.daily_prices(epic, HISTORY_BARS)
        bars = scale(to_bars(epic, prices), divisor)
        giorni = Counter(t.strftime("%a") for t in bars.time)
        if not len(bars):
            out.append(f"{name}: nessuna barra")
            continue
        netto = backtest.run(_instrument(name, epic, spread), bars)
        lordo = backtest.run(_instrument(name, epic, 0.0), bars)
        out.append(f"{name}: {len(bars)} barre dal {bars.time[0]:%Y-%m-%d} al {bars.time[-1]:%Y-%m-%d} "
                   f"· giorni {dict(giorni)}")
        out.append(f"   netto (spread {spread}): {backtest.summary(netto)}")
        out.append(f"   lordo (senza costi):    {backtest.summary(lordo)}")
    return "\n".join(out)


if __name__ == "__main__":
    try:
        print(run())
    except (IGConfigError, IGAPIError, requests.RequestException) as exc:
        print(f"IG weekend fallito: {exc.__class__.__name__}: {exc}", file=sys.stderr)
        sys.exit(1)
