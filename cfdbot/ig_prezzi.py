"""Prezzo più recente del bot paper letto da IG, al posto di Yahoo. Solo `last_price`.

Le barre giornaliere (storia e segnali) restano quelle di Yahoo: la storia IG è limitata dall'allowance
e il bot ne ha bisogno a ogni giro. Si cambia solo il prezzo più recente, che il bot usa per entrate,
uscite e per il controllo di freschezza (MAX_PRICE_AGE).
Se IG non risponde, o il mercato non è negoziabile, resta il prezzo di Yahoo.
"""
from __future__ import annotations

import logging
from dataclasses import replace
from datetime import datetime, timezone
from typing import Callable

import requests

from .data import Bars
from .ig_client import IGAPIError, IGConfigError
from .ig_exec import IGExec, exec_config

log = logging.getLogger("cfdbot.ig_prezzi")

# Simbolo Yahoo -> (epic IG, divisore). WTI e Brent sono quotati in centesimi su IG.
MAPPA: dict[str, tuple[str, float]] = {
    "GC=F": ("CS.D.CFEGOLD.CEB.IP", 1.0),
    "CL=F": ("CC.D.CL.UEB.IP", 100.0),
    "BZ=F": ("CC.D.LCO.UNC.IP", 100.0),
    "^GSPC": ("IX.D.SPTRD.IEB.IP", 1.0),
    "^NDX": ("IX.D.NASDAQ.IEB.IP", 1.0),
}


def prezzo_medio(dettagli: dict, divisore: float) -> float | None:
    """Punto medio bid/ask in unità di mercato; None se il mercato non è negoziabile o non ha quote."""
    if dettagli.get("market_status") != "TRADEABLE":
        return None
    bid, offer = dettagli.get("bid"), dettagli.get("offer")
    if bid is None or offer is None:
        return None
    return (float(bid) + float(offer)) / 2 / divisore


def con_ig(fetcher: Callable[..., Bars], client, now_fn: Callable[[], datetime] = lambda: datetime.now(timezone.utc)):
    """Avvolge il fetcher: per i simboli in MAPPA sostituisce solo last_price con quello di IG."""
    def fetch_con_ig(symbol: str, *args, **kwargs) -> Bars:
        bars = fetcher(symbol, *args, **kwargs)
        if symbol not in MAPPA:
            return bars
        epic, divisore = MAPPA[symbol]
        try:
            prezzo = prezzo_medio(client.market_details(epic), divisore)
        except (IGAPIError, requests.RequestException, ValueError, KeyError) as exc:
            log.warning("%s: prezzo IG non letto (%s), resta quello di Yahoo", symbol, exc)
            return bars
        if prezzo is None:
            log.info("%s: mercato IG non negoziabile, resta il prezzo di Yahoo", symbol)
            return bars
        return replace(bars, last_price=prezzo, last_price_time=now_fn())
    return fetch_con_ig


def fetcher_per_il_bot(fetcher: Callable[..., Bars], env=None) -> Callable[..., Bars]:
    """Se il trading IG è acceso, legge i prezzi recenti da IG con una sola connessione per corsa."""
    try:
        cfg = exec_config(env)
    except IGConfigError as exc:
        log.warning("[ig_prezzi] configurazione IG non valida, uso Yahoo: %s", exc)
        return fetcher
    if cfg is None:
        return fetcher
    client = IGExec(cfg)
    try:
        client.login()
    except (IGAPIError, requests.RequestException) as exc:
        log.warning("[ig_prezzi] login IG non riuscito, uso Yahoo: %s", exc)
        return fetcher
    return con_ig(fetcher, client)
