"""Registro dei segnali sui mercati weekend IG: solo registrazione, nessun ordine, nessun messaggio.

Lo chiama il bot IG a ogni giro (solo se IG_TRADING=on), con lo stesso client, senza login in più.
Per i quattro prodotti weekend (ig_weekend.WEEKEND):
  * tiene in cache le barre giornaliere IG (una richiesta al giorno; 260 barre al primo caricamento);
  * applica la stessa strategia del bot (strategy.evaluate) alle barre complete;
  * registra una riga "valutazione" per barra nuova e una riga "segnale" per ogni segnale;
  * ricostruisce l'esito di ogni segnale con le regole del backtest: ingresso all'apertura della barra
    successiva, uscita allo stop o al target (se nella stessa barra si toccano entrambi, vince lo stop),
    costi = spread della tabella WEEKEND più il finanziamento overnight del backtest. Nessun limite di tempo.
Conta solo i segnali da quando il registro è partito: quelli più vecchi sono già nel backtest.
Il primo caricamento costa circa 1.040 punti di allowance: parte solo se il residuo basta
(FULL_LOAD_MIN), così non toglie dati al bot dei mercati feriali.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone

from . import backtest, strategy
from .data import Bars, completed_daily
from .ig_client import IGAPIError
from .ig_exec import to_bars
from .ig_weekend import WEEKEND, scale

log = logging.getLogger("cfdbot.weekend")

BARS_FULL = 260            # barre al primo caricamento (come ig_weekend.HISTORY_BARS)
BARS_REFRESH = 5           # barre richieste per aggiornare la cache
BARS_MAX_AGE = timedelta(hours=20)
FULL_LOAD_MIN = 3000       # residuo minimo per il primo caricamento (4 prodotti × 260 barre)
REFRESH_FLOOR = 1000       # sotto questo residuo non si aggiorna nulla
PROBE_EVERY = timedelta(hours=12)   # sonda dell'allowance mentre il primo caricamento è in attesa


def _state(st: dict) -> dict:
    return st.setdefault("weekend", {"inizio": None, "bars": {}, "ultima_valutazione": {}, "registro": []})


def _utc(stamp: str) -> datetime:
    when = datetime.fromisoformat(stamp)
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def _da_cache(entry: dict, epic: str) -> Bars:
    return Bars(symbol=epic, time=[_utc(t) for t in entry["time"]], open=list(entry["open"]),
                high=list(entry["high"]), low=list(entry["low"]), close=list(entry["close"]), source="ig")


def _ha_storia(g: dict, epic: str) -> bool:
    entry = g["bars"].get(epic)
    return bool(entry) and len(entry["time"]) >= strategy.MIN_BARS


def _refresh(client, g: dict, epic: str, divisor: float, now: datetime,
             allowance: int | None) -> tuple[Bars | None, int | None]:
    """Barre IG del prodotto, dalla cache. Chiede dati a IG solo se la cache è vecchia o manca."""
    entry = g["bars"].get(epic)
    if _ha_storia(g, epic) and now - _utc(entry["fetched"]) < BARS_MAX_AGE:
        return _da_cache(entry, epic), allowance
    primo_caricamento = not _ha_storia(g, epic)
    if primo_caricamento:
        if allowance is None or allowance < FULL_LOAD_MIN:
            log.warning("[weekend] primo caricamento di %s rimandato: allowance %s", epic, allowance)
            return (_da_cache(entry, epic) if entry else None), allowance
        num = BARS_FULL
    else:
        if allowance is not None and allowance < REFRESH_FLOOR:
            return _da_cache(entry, epic), allowance
        num = BARS_REFRESH
    prices, allowance = client.daily_prices(epic, num)
    new = scale(to_bars(epic, prices), divisor)
    merged: dict[str, tuple] = {}
    if entry:
        for t, o, h, lo, c in zip(entry["time"], entry["open"], entry["high"], entry["low"], entry["close"]):
            merged[t] = (o, h, lo, c)
    for t, o, h, lo, c in zip(new.time, new.open, new.high, new.low, new.close):
        merged[t.isoformat()] = (o, h, lo, c)
    stamps = sorted(merged, key=_utc)[-BARS_FULL:]
    g["bars"][epic] = {
        "fetched": now.isoformat(), "time": stamps,
        "open": [merged[t][0] for t in stamps], "high": [merged[t][1] for t in stamps],
        "low": [merged[t][2] for t in stamps], "close": [merged[t][3] for t in stamps],
    }
    return _da_cache(g["bars"][epic], epic), allowance


def _esito(row: dict, bars: Bars, entrata: int, setup: strategy.Setup, spread: float) -> None:
    """Ingresso all'apertura della barra `entrata`, poi primo stop o target, come nel backtest."""
    entry = bars.open[entrata]
    stop, target = strategy.levels(setup.direction, entry, setup.atr)
    s = 1 if setup.direction == "LONG" else -1
    risk = abs(entry - stop)
    row.update(stato="aperto", ingresso_il=bars.time[entrata].date().isoformat(), ingresso=round(entry, 4),
               stop=round(stop, 4), target=round(target, 4))
    for j in range(entrata, len(bars)):
        hit_stop = bars.low[j] <= stop if s > 0 else bars.high[j] >= stop
        hit_target = bars.high[j] >= target if s > 0 else bars.low[j] <= target
        if not (hit_stop or hit_target):
            continue
        price, how = (stop, "stop") if hit_stop else (target, "target")
        costo = spread + backtest.OVERNIGHT * entry * (j - entrata)
        row.update(stato="chiuso", esito=how, uscita_il=bars.time[j].date().isoformat(),
                   R_lordo=round((price - entry) * s / risk, 3),
                   R_netto=round(((price - entry) * s - costo) / risk, 3))
        return


def _segnali(name: str, epic: str, spread: float, bars: Bars, inizio: date) -> list[dict]:
    """Tutti i segnali della strategia sulle barre complete, dalla data di partenza in poi."""
    rows = []
    for i in range(strategy.MIN_BARS - 1, len(bars)):
        giorno = bars.time[i].date()
        if giorno < inizio:
            continue
        setup = strategy.evaluate(bars.upto(i + 1))
        if setup is None:
            continue
        row = {"tipo": "segnale", "mercato": name, "epic": epic, "barra_segnale": giorno.isoformat(),
               "direzione": setup.direction, "tipo_segnale": setup.kind, "spread_tabella": spread,
               "stato": "in attesa dell'apertura successiva", "esito": None, "R_lordo": None, "R_netto": None}
        if i + 1 < len(bars):
            _esito(row, bars, i + 1, setup, spread)
        rows.append(row)
    return rows


def _aggiorna_segnale(g: dict, now: datetime, riga: dict) -> None:
    """Un segnale è una sola riga: quando cambia stato (entrata, uscita) la riga si aggiorna."""
    for esistente in g["registro"]:
        if (esistente.get("tipo") == "segnale" and esistente["epic"] == riga["epic"]
                and esistente["barra_segnale"] == riga["barra_segnale"]):
            esistente.update(riga)
            return
    g["registro"].append({"quando": now.isoformat(), **riga})


def run_pass(now: datetime, st: dict, client) -> None:
    """Un passaggio: aggiorna la cache, registra valutazioni e segnali. Non apre né chiude ordini."""
    g = _state(st)
    if g["inizio"] is None:
        g["inizio"] = now.date().isoformat()
    inizio = date.fromisoformat(g["inizio"])
    allowance = None
    if any(not _ha_storia(g, epic) for _, epic, _, _ in WEEKEND):
        ultima = g.get("ultima_sonda")
        if ultima and now - _utc(ultima) < PROBE_EVERY:
            return   # si aspetta la prossima sonda: il bot gira ogni quarto d'ora, l'allowance no
        # Sonda da 1 punto: serve il residuo prima di decidere il primo caricamento.
        _, allowance = client.daily_prices(WEEKEND[0][1], 1)
        g["ultima_sonda"] = now.isoformat()
    for name, epic, divisor, spread in WEEKEND:
        try:
            bars, allowance = _refresh(client, g, epic, divisor, now, allowance)
        except IGAPIError as exc:
            log.error("[weekend] %s non aggiornato: %s", name, exc)
            continue
        if bars is None or len(bars) < strategy.MIN_BARS:
            continue
        done = completed_daily(bars, now)
        if len(done) < strategy.MIN_BARS:
            continue
        for riga in _segnali(name, epic, spread, done, inizio):
            _aggiorna_segnale(g, now, riga)
        ultima = done.time[-1].date()
        if ultima >= inizio and g["ultima_valutazione"].get(epic) != ultima.isoformat():
            setup = strategy.evaluate(done)
            g["registro"].append({
                "tipo": "valutazione", "quando": now.isoformat(), "mercato": name, "epic": epic,
                "barra": ultima.isoformat(), "chiusura": round(done.close[-1], 4),
                "direzione": setup.direction if setup else None,
                "tipo_segnale": setup.kind if setup else None})
            g["ultima_valutazione"][epic] = ultima.isoformat()
