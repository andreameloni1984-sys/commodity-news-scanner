"""Strumenti seguiti dal bot."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Instrument:
    key: str
    name: str
    yahoo: str          # simbolo dati (Yahoo Finance)
    t212: str           # nome indicativo del CFD su Trading 212
    spread: float       # spread tipico stimato, in punti di prezzo (per backtest e avvisi)
    decimals: int
    currency: str = "USD"
    observation: bool = False   # aggiunto dopo il test su 59 strumenti: misurato a parte, non ancora "provato"


INSTRUMENTS: tuple[Instrument, ...] = (
    Instrument("oro", "Oro", "GC=F", "Gold", 0.40, 2),
    Instrument("wti", "Petrolio WTI", "CL=F", "Oil (WTI)", 0.03, 2),
    Instrument("sp500", "S&P 500", "^GSPC", "US 500", 0.70, 1),
    Instrument("nasdaq", "Nasdaq 100", "^NDX", "US 100", 2.00, 1),
    Instrument("eurusd", "EUR/USD", "EURUSD=X", "EUR/USD", 0.00008, 5),
    # Test 10 anni (dicembre 2026): argento +9R su 117 operazioni (+6/+3 nelle due metà),
    # Eni +17R su 104 (+13/+5). In osservazione: su 59 strumenti qualche promosso può essere fortuna.
    Instrument("argento", "Argento", "SI=F", "Silver", 0.03, 3, observation=True),
    Instrument("eni", "Eni", "ENI.MI", "Eni", 0.012, 3, currency="EUR", observation=True),
    # Brent: +17R su 97 operazioni (+4/+13). Si muove quasi come il WTI: se arrivano due segnali
    # uguali, aprirne uno solo.
    Instrument("brent", "Petrolio Brent", "BZ=F", "Oil (Brent)", 0.03, 2, observation=True),
)

BY_KEY = {i.key: i for i in INSTRUMENTS}
