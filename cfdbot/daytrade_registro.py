"""Registro del segnale del giorno in sola registrazione: nessun messaggio, nessun ordine.

Il modulo daytrade non è collegato alla produzione. Questo registro guarda gli stessi segnali
alle stesse ore (10:00 e 15:00 ora di Roma) e salva in st["giorno"]:
  * una riga "valutazione" per strumento e sessione, anche quando non c'è segnale;
  * una riga "segnale" per ogni segnale, chiusa a fine sessione con lo stesso calcolo del backtest
    (funzione simulate di daytrade).
Non importa notify e non tocca il conto IG. Serve a misurare il modulo fuori campione.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import Callable

from .daytrade import INSTRUMENTS, ROME, SLOTS, DaySignal, evaluate, simulate
from .data import Bars, DataError, fetch

log = logging.getLogger("cfdbot.daytrade_registro")

WINDOW = timedelta(minutes=55)   # la sessione si registra nei primi 55 minuti dopo l'orario
KEEP_SLOTS = 60                  # quante sessioni tenere nel controllo dei doppioni
BY_KEY = {i.key: i for i in INSTRUMENTS}


def _state(st: dict) -> dict:
    return st.setdefault("giorno", {"visti": {}, "registro": []})


def _close_finished(now: datetime, g: dict, fetcher: Callable[..., Bars]) -> None:
    """Chiude i segnali le cui sessioni sono finite, con lo stesso calcolo del backtest."""
    for row in g["registro"]:
        if row.get("tipo") != "segnale" or row.get("stato") != "aperto":
            continue
        end = datetime.fromisoformat(row["fine_sessione"])
        if now < end:
            continue
        inst = BY_KEY[row["strumento"]]
        try:
            bars = fetcher(inst.yahoo, range_="60d", interval="1h")
        except DataError as exc:
            log.warning("%s: chiusura rimandata (%s)", inst.name, exc)
            continue
        sig = DaySignal(inst.key, row["direzione"], row["voti"], row["forza"], 0.0, 0.0, 0.0, row["atr"])
        res = simulate(inst, bars, date.fromisoformat(row["giorno"]), sig)
        if res is None:
            if now >= end + timedelta(days=1):
                row.update(stato="senza dati", chiuso_il=now.isoformat())
            continue
        r, how = res
        row.update(stato="chiuso", esito=how, R_netto=round(r, 3), chiuso_il=now.isoformat())


def run_pass(now: datetime, st: dict, fetcher: Callable[..., Bars] = fetch) -> None:
    """Un passaggio: chiude i segnali finiti e registra le sessioni in corso. Non invia nulla."""
    g = _state(st)
    local = now.astimezone(ROME)
    if local.weekday() > 4:
        return
    _close_finished(now, g, fetcher)
    day = local.date()
    for slot, cfg in SLOTS.items():
        key = f"{day.isoformat()}|{slot}"
        start = datetime.combine(day, cfg["at"], ROME)
        if key in g["visti"] or not (start <= local < start + WINDOW):
            continue
        end = datetime.combine(day, cfg["exit"], ROME)
        rows, complete = [], True
        for inst in (i for i in INSTRUMENTS if i.slot == slot):
            try:
                bars = fetcher(inst.yahoo, range_="60d", interval="1h")
            except DataError as exc:
                log.warning("%s: dati non disponibili (%s)", inst.name, exc)
                complete = False
                continue
            sig = evaluate(inst, bars, day)
            base = {"giorno": day.isoformat(), "sessione": slot, "strumento": inst.key, "quando": now.isoformat()}
            if sig is None:
                rows.append({"tipo": "valutazione", "segnale": None, **base})
            else:
                rows.append({"tipo": "segnale", "direzione": sig.direction, "forza": sig.strength,
                             "voti": sig.votes, "atr": sig.atr, "fine_sessione": end.isoformat(),
                             "stato": "aperto", "esito": None, "R_netto": None, **base})
        if complete:   # se un dato manca, la sessione si riprova alla corsa successiva
            g["registro"].extend(rows)
            g["visti"][key] = now.isoformat()
    g["visti"] = {k: g["visti"][k] for k in sorted(g["visti"])[-KEEP_SLOTS:]}
