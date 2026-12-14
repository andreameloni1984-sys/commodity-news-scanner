"""Registro orario di oro e Nasdaq: solo registrazione, nessun ordine, nessun messaggio.

Stessa strategia del bot (strategy.evaluate), ma su barre orarie IG invece che giornaliere.
Il test di frequenza su due anni ha dato: oro e Nasdaq positivi, gli altri sei strumenti in perdita.
Questo registro raccoglie dati veri, per qualche mese, prima di decidere se cambiare qualcosa.
Non entra nel bot: nessun ordine, nessun messaggio, nessun cambio di regola.

Lo chiama il bot IG a ogni giro, con lo stesso client. Per ogni barra oraria completa:
  * una riga "valutazione" (con o senza segnale);
  * per ogni segnale una riga "segnale": ingresso all'apertura della barra successiva, con lo spread
    letto da IG su quella barra; uscita al primo stop o target sulle barre seguenti (se nella stessa
    barra si toccano entrambi, vince lo stop). Nessun limite di tempo.
Le ore di permanenza sono registrate; il finanziamento overnight non è incluso e si applica dopo.
Conta solo dalla partenza del registro.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from . import strategy
from .data import Bars
from .ig_client import IGAPIError
from .ig_weekend import hourly_rows

log = logging.getLogger("cfdbot.orario")

# Epic dei prodotti weekday IG, gli stessi del bot (ig_trade.MARKETS): qui solo lettura.
MARKETS = (("Oro", "CS.D.CFEGOLD.CEB.IP"), ("Nasdaq 100", "IX.D.NASDAQ.IEB.IP"))
BARS_FULL = 260            # barre orarie al primo caricamento (la strategia ne usa 210)
BARS_REFRESH = 3           # barre orarie richieste a ogni aggiornamento
BARS_MAX_AGE = timedelta(hours=1)
HOUR = timedelta(hours=1)
FULL_LOAD_MIN = 3000       # residuo minimo per il primo caricamento (2 prodotti × 260 barre)
REFRESH_FLOOR = 1000       # sotto questo residuo non si aggiorna nulla
PROBE_EVERY = timedelta(hours=12)


def _state(st: dict) -> dict:
    return st.setdefault("orario", {"inizio": None, "bars": {}, "ultima_sonda": None,
                                    "ultima_valutazione": {}, "registro": []})


def _utc(stamp: str) -> datetime:
    when = datetime.fromisoformat(stamp)
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def _mid(q: tuple[float, float]) -> float:
    return (q[0] + q[1]) / 2


def _da_cache(entry: dict, epic: str) -> Bars:
    return Bars(symbol=epic, time=[_utc(t) for t in entry["time"]], open=list(entry["open"]),
                high=list(entry["high"]), low=list(entry["low"]), close=list(entry["close"]), source="ig")


def _ha_storia(g: dict, epic: str) -> bool:
    entry = g["bars"].get(epic)
    return bool(entry) and len(entry["time"]) >= strategy.MIN_BARS


def _refresh(client, g: dict, epic: str, now: datetime, allowance: int | None) -> tuple[dict | None, int | None]:
    """Barre orarie IG dalla cache. Chiede dati a IG al massimo una volta all'ora."""
    entry = g["bars"].get(epic)
    if _ha_storia(g, epic) and now - _utc(entry["fetched"]) < BARS_MAX_AGE:
        return entry, allowance
    if not _ha_storia(g, epic):
        if allowance is None or allowance < FULL_LOAD_MIN:
            log.warning("[orario] primo caricamento di %s rimandato: allowance %s", epic, allowance)
            return entry, allowance
        num = BARS_FULL
    else:
        if allowance is not None and allowance < REFRESH_FLOOR:
            return entry, allowance
        num = BARS_REFRESH
    prices, allowance = client.hourly_prices(epic, num)
    merged: dict[str, tuple] = {}
    if entry:
        for t, o, h, lo, c, sp in zip(entry["time"], entry["open"], entry["high"], entry["low"],
                                      entry["close"], entry["spread"]):
            merged[t] = (o, h, lo, c, sp)
    for when, open_q, high_q, low_q, close_q in hourly_rows(prices):
        merged[when.isoformat()] = (_mid(open_q), _mid(high_q), _mid(low_q), _mid(close_q),
                                    open_q[1] - open_q[0])
    stamps = sorted(merged, key=_utc)[-BARS_FULL:]
    g["bars"][epic] = {
        "fetched": now.isoformat(), "time": stamps,
        "open": [merged[t][0] for t in stamps], "high": [merged[t][1] for t in stamps],
        "low": [merged[t][2] for t in stamps], "close": [merged[t][3] for t in stamps],
        "spread": [merged[t][4] for t in stamps],
    }
    return g["bars"][epic], allowance


def _esito(row: dict, bars: Bars, spreads: list[float], entrata: int, setup: strategy.Setup) -> None:
    """Ingresso all'apertura della barra `entrata` con lo spread letto da IG; poi stop o target."""
    entry = bars.open[entrata]
    stop, target = strategy.levels(setup.direction, entry, setup.atr)
    s = 1 if setup.direction == "LONG" else -1
    risk = abs(entry - stop)
    costo = spreads[entrata]
    row.update(stato="aperto", ingresso_il=bars.time[entrata].isoformat(), ingresso=round(entry, 4),
               stop=round(stop, 4), target=round(target, 4), spread_ingresso=round(costo, 4))
    for j in range(entrata, len(bars)):
        hit_stop = bars.low[j] <= stop if s > 0 else bars.high[j] >= stop
        hit_target = bars.high[j] >= target if s > 0 else bars.low[j] <= target
        if not (hit_stop or hit_target):
            continue
        price, how = (stop, "stop") if hit_stop else (target, "target")
        row.update(stato="chiuso", esito=how, uscita_il=bars.time[j].isoformat(), ore_aperta=j - entrata + 1,
                   R_lordo=round((price - entry) * s / risk, 3),
                   R_netto=round(((price - entry) * s - costo) / risk, 3))
        return


def _segnali(nome: str, epic: str, bars: Bars, spreads: list[float], inizio: datetime) -> list[dict]:
    """Tutti i segnali della strategia sulle barre complete, dalla partenza in poi."""
    rows = []
    for i in range(strategy.MIN_BARS - 1, len(bars)):
        quando = bars.time[i]
        if quando < inizio:
            continue
        setup = strategy.evaluate(bars.upto(i + 1))
        if setup is None:
            continue
        row = {"tipo": "segnale", "mercato": nome, "epic": epic, "barra_segnale": quando.isoformat(),
               "direzione": setup.direction, "tipo_segnale": setup.kind,
               "stato": "in attesa dell'apertura successiva", "esito": None,
               "R_lordo": None, "R_netto": None}
        if i + 1 < len(bars):
            _esito(row, bars, spreads, i + 1, setup)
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
    """Un passaggio: aggiorna la cache oraria, registra valutazioni e segnali. Non apre né chiude ordini."""
    g = _state(st)
    if g["inizio"] is None:
        g["inizio"] = now.isoformat()
    inizio = _utc(g["inizio"])
    allowance = None
    if any(not _ha_storia(g, epic) for _, epic in MARKETS):
        ultima = g.get("ultima_sonda")
        if ultima and now - _utc(ultima) < PROBE_EVERY:
            return   # si aspetta la prossima sonda: il bot gira ogni quarto d'ora, l'allowance no
        _, allowance = client.hourly_prices(MARKETS[0][1], 1)   # sonda da 1 punto
        g["ultima_sonda"] = now.isoformat()
    for nome, epic in MARKETS:
        try:
            entry, allowance = _refresh(client, g, epic, now, allowance)
        except IGAPIError as exc:
            log.error("[orario] %s non aggiornato: %s", nome, exc)
            continue
        if entry is None or not _ha_storia(g, epic):
            continue
        # Solo barre complete: l'ora si chiude quando è passata un'ora dall'inizio della barra.
        n_done = sum(1 for t in entry["time"] if _utc(t) + HOUR <= now)
        if n_done < strategy.MIN_BARS:
            continue
        bars = _da_cache({**entry, **{k: entry[k][:n_done] for k in ("time", "open", "high", "low", "close")}}, epic)
        spreads = entry["spread"][:n_done]
        for riga in _segnali(nome, epic, bars, spreads, inizio):
            _aggiorna_segnale(g, now, riga)
        ultima = bars.time[-1]
        if ultima >= inizio and g["ultima_valutazione"].get(epic) != ultima.isoformat():
            setup = strategy.evaluate(bars)
            g["registro"].append({
                "tipo": "valutazione", "quando": now.isoformat(), "mercato": nome, "epic": epic,
                "barra": ultima.isoformat(), "chiusura": round(bars.close[-1], 4),
                "direzione": setup.direction if setup else None,
                "tipo_segnale": setup.kind if setup else None})
            g["ultima_valutazione"][epic] = ultima.isoformat()
