"""Segnali di Gagarin eseguiti sul conto DEMO IG: ogni segnale apre un'operazione.

Come funziona, a ogni esecuzione oraria del bot (solo se IG_TRADING=on):
1. Aggiorna le barre giornaliere IG (una volta al giorno: 260 barre la prima volta, poi solo
   le ultime). Il bot non usa più Yahoo per questi strumenti: la strategia gira sui prezzi IG.
2. Su ogni barra giornaliera chiusa nuova valuta la strategia (la stessa del bot).
3. Se c'è un segnale, apre l'operazione al prezzo IG del momento, con il 25% del capitale libero.
   Stop e take profit stanno sul server IG. Se la posizione è ancora aperta dopo 5 giorni di borsa
   (come nel backtest) il bot la chiude a mercato.
4. Segue le posizioni aperte: se non ci sono più, sono state chiuse da stop, target o dal tempo.

Il bot paper (cfdbot.main) resta com'era: il suo registro e il suo backtest non cambiano.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

from . import ig_sizing, orario_registro, strategy, weekend_registro
from .data import Bars, completed_daily
from .ig_client import IGAPIError, IGPermessoError
from .ig_exec import IGExec, exec_config, to_bars

log = logging.getLogger("cfdbot.ig")

BARS_FULL = 260            # barre al primo caricamento (la strategia ne usa 210)
BARS_REFRESH = 5           # barre richieste ogni giorno per aggiornare la cache
BARS_MAX_AGE = timedelta(hours=20)
ALLOWANCE_FLOOR = 300      # sotto questo residuo di dati storici IG non si chiede altro
PENDING_DEAL_AFTER = timedelta(minutes=5)
TRADES_KEY = "trades"


@dataclass(frozen=True)
class IGMarket:
    key: str
    epic: str
    currency: str                 # valuta dello strumento
    display_div: float = 1.0      # divisore per mostrare il prezzo in unità (WTI e Brent sono in centesimi)


# Epic verificati con la ricerca e il dettaglio IG (scadenza "-", cioè continuo).
MARKETS: dict[str, IGMarket] = {
    "oro": IGMarket("oro", "CS.D.CFEGOLD.CEB.IP", "USD"),
    "wti": IGMarket("wti", "CC.D.CL.UEB.IP", "USD", 100.0),
    "brent": IGMarket("brent", "CC.D.LCO.UNC.IP", "USD", 100.0),
    "nasdaq": IGMarket("nasdaq", "IX.D.NASDAQ.IEB.IP", "USD"),
    "sp500": IGMarket("sp500", "IX.D.SPTRD.IEB.IP", "USD"),
    # Bitcoin "$0,1" (un punto vale 0,10 USD): è la versione che entra nei 50 € alla taglia minima 0,01.
    # Il Bitcoin "$1" (CS.D.BITCOIN.CEB.IP) non entra: circa 220 € di margine alla taglia minima.
    "btc": IGMarket("btc", "CS.D.BITCOIN.CEBM.IP", "USD"),
    "eni": IGMarket("eni", "EF.D.ENIIM.CASH.IP", "EUR"),
}


def _utc(stamp: str) -> datetime | None:
    try:
        when = datetime.fromisoformat(stamp)
    except (TypeError, ValueError):
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def _ig_state(st: dict) -> dict:
    ig = st.setdefault("ig", {"trades": [], "bars": {}, "last_eval": {}, "waiting": {},
                              "ledger": {"realized_eur": 0.0, "seen": [], "started": None},
                              "registro": []})
    ig.setdefault("registro", [])
    ig.setdefault("dati_mancanti", {})
    return ig


REGISTRY_FIELDS = ("reference", "dateUtc", "openDateUtc", "instrumentName", "period",
                   "transactionType", "size", "openLevel", "closeLevel", "profitAndLoss",
                   "currency", "cashTransaction")


def _log(st: dict, now: datetime, tipo: str, **campi) -> None:
    """Registro di tutto ciò che il bot IG decide o osserva: valutazioni, ordini, chiusure, conto."""
    _ig_state(st)["registro"].append({"quando": now.isoformat(), "tipo": tipo, **campi})


def _riga(row: dict) -> dict:
    return {campo: row.get(campo) for campo in REGISTRY_FIELDS}


def _posizione(trade: dict) -> dict:
    return {"mercato": trade.get("key"), "epic": trade.get("epic"), "dealId": trade.get("dealId"),
            "dealReference": trade.get("dealReference"), "direzione": trade.get("direction"),
            "size": trade.get("size"), "margin_eur": trade.get("margin_eur"),
            "entry_ig": trade.get("entry_ig"), "stop_ig": trade.get("stop_ig"),
            "target_ig": trade.get("target_ig"), "setup": trade.get("setup"),
            "aperta_il": trade.get("opened_at")}


def _segnale(market: IGMarket, bar_id: str, setup: strategy.Setup) -> dict:
    return {"mercato": market.key, "barra": bar_id, "direzione": setup.direction, "tipo_segnale": setup.kind}


def _cached_bars(entry: dict, key: str) -> Bars:
    return Bars(symbol=key, time=[_utc(t) for t in entry["time"]], open=entry["open"],
                high=entry["high"], low=entry["low"], close=entry["close"], source="ig")


def refresh_bars(client: IGExec, st: dict, market: IGMarket, now: datetime) -> Bars | None:
    """Barre giornaliere IG, dalla cache. Chiede dati a IG solo una volta al giorno."""
    ig = _ig_state(st)
    entry = ig["bars"].get(market.key)
    fresh = entry and _utc(entry["fetched"]) and now - _utc(entry["fetched"]) < BARS_MAX_AGE
    if entry and fresh and len(entry["time"]) >= strategy.MIN_BARS:
        return _cached_bars(entry, market.key)
    num = BARS_FULL if not entry or len(entry["time"]) < strategy.MIN_BARS else BARS_REFRESH
    prices, allowance = client.daily_prices(market.epic, num)
    if allowance is not None and allowance < ALLOWANCE_FLOOR:
        log.warning("[IG] allowance dati storici quasi esaurita (%s): niente aggiornamento", allowance)
        return _cached_bars(entry, market.key) if entry else None
    new = to_bars(market.epic, prices)
    merged: dict[str, tuple] = {}
    if entry:
        for row in zip(entry["time"], entry["open"], entry["high"], entry["low"], entry["close"]):
            merged[row[0]] = row[1:]
    for t, o, h, lo, c in zip(new.time, new.open, new.high, new.low, new.close):
        merged[t.isoformat()] = (o, h, lo, c)
    stamps = sorted(merged, key=_utc)[-BARS_FULL:]
    ig["bars"][market.key] = {
        "fetched": now.isoformat(), "time": stamps,
        "open": [merged[t][0] for t in stamps], "high": [merged[t][1] for t in stamps],
        "low": [merged[t][2] for t in stamps], "close": [merged[t][3] for t in stamps],
    }
    return _cached_bars(ig["bars"][market.key], market.key)


def refresh_ledger(client: IGExec, st: dict, now: datetime) -> None:
    """Somma i risultati EUR delle operazioni chiuse dopo l'avvio, senza contarle due volte."""
    ig = _ig_state(st)
    ledger = ig["ledger"]
    if not ledger.get("started"):
        ledger["started"] = now.isoformat()
    started = _utc(ledger["started"])
    seen = set(ledger["seen"])
    for row in client.transactions():
        reference = row.get("reference")
        if not reference or reference in seen:
            continue
        seen.add(reference)
        when = _utc(row.get("dateUtc") or "")
        if started and when and when < started:
            continue
        _log(st, now, "movimento_conto" if row.get("cashTransaction") else "transazione", riga=_riga(row))
        if row.get("cashTransaction"):
            continue
        profit = _parse_eur(row.get("profitAndLoss"))
        if profit is None:
            log.warning("[IG] risultato non in EUR, non conteggiato: ref=%s", reference)
            continue
        ledger["realized_eur"] = round(ledger["realized_eur"] + profit, 2)
    ledger["seen"] = sorted(seen)


def _parse_eur(text) -> float | None:
    raw = str(text or "").replace("−", "-")
    if "EUR" not in raw.upper() and "€" not in raw:
        return None
    match = re.search(r"\d+(?:[.,]\d+)?", raw)
    if not match:
        return None
    value = float(match.group(0).replace(",", "."))
    return -value if "-" in raw else value


def pool(st: dict) -> float:
    return ig_sizing.pool_eur([_ig_state(st)["ledger"]["realized_eur"]])


def _free_eur(st: dict) -> float:
    trades = _ig_state(st)["trades"]
    return ig_sizing.free_eur(pool(st), [float(t.get("margin_eur", 0.0)) for t in trades])


def execute(client: IGExec, st: dict, market: IGMarket, setup: strategy.Setup,
            eurusd: float | None, now: datetime, info: dict | None = None) -> tuple[str, str]:
    """Apre l'operazione. Restituisce (esito, testo): esito 'aperta', 'saltato' o 'attesa'.

    Se `info` è un dizionario, vi scrive lo snapshot IG letto per la decisione.
    """
    details = client.market_details(market.epic)
    if info is not None:
        # Lo snapshot IG cambia in tempo reale: si registra quello letto per decidere l'ordine.
        info.update({"bid_ig": details.get("bid"), "offer_ig": details.get("offer"),
                     "snapshot_ig_ora": details.get("update_time"), "letto_alle": now.isoformat(),
                     "stato_mercato": details.get("market_status")})
    if details.get("market_status") != "TRADEABLE":
        return "attesa", f"{market.key}: mercato IG non negoziabile ({details.get('market_status')})"
    bid, offer = details.get("bid"), details.get("offer")
    if bid is None or offer is None:
        return "attesa", f"{market.key}: prezzo IG non disponibile"
    mid = (float(bid) + float(offer)) / 2
    stop, target = strategy.levels(setup.direction, mid, setup.atr)
    stop_dist, target_dist = abs(mid - stop), abs(target - mid)
    fx_needed = market.currency == "USD"
    if fx_needed and not eurusd:
        return "attesa", f"{market.key}: cambio EUR/USD non disponibile"
    eur_per_unit = (1 / eurusd) if fx_needed else 1.0
    trades = _ig_state(st)["trades"]
    free = ig_sizing.free_eur(pool(st), [float(t.get("margin_eur", 0.0)) for t in trades])
    floor = details.get("min_stop_or_profit_distance") or 0
    plan = ig_sizing.plan_order(
        free=free, price=mid, stop_distance=stop_dist,
        margin_factor_pct=details.get("margin_factor_pct") or 0,
        min_deal_size=details.get("min_deal_size") or 0, min_stop_distance=floor,
        value_per_pip=details.get("value_of_one_pip") or 1.0, eur_per_unit=eur_per_unit)
    if not plan.ok:
        return "saltato", f"{market.key}: {plan.reason}"
    if target_dist < floor:
        return "saltato", f"{market.key}: target sotto la distanza minima IG ({floor})"

    side = "BUY" if setup.direction == "LONG" else "SELL"
    reference = "GAG" + now.strftime("%y%m%d%H%M%S%f")[:15]
    body = {"currencyCode": market.currency, "dealReference": reference, "direction": side,
            "epic": market.epic, "expiry": "-", "forceOpen": True, "guaranteedStop": False,
            "orderType": "MARKET", "size": plan.size,
            "stopDistance": round(stop_dist, 2), "limitDistance": round(target_dist, 2)}
    client.open_position(body)
    try:
        confirm = client.confirm(reference)
    except IGAPIError:
        confirm = {}
    if confirm.get("dealStatus") == "REJECTED":
        return "saltato", f"{market.key}: ordine rifiutato ({confirm.get('reason') or 'motivo non indicato'})"
    trade = {"key": market.key, "epic": market.epic, "direction": side, "size": plan.size,
             "margin_eur": plan.margin_eur, "dealReference": reference,
             "dealId": confirm.get("dealId"), "opened_at": now.isoformat(),
             "entry_ig": round(mid / market.display_div, 4), "stop_ig": round(stop / market.display_div, 4),
             "target_ig": round(target / market.display_div, 4), "setup": setup.kind}
    trades.append(trade)
    unit = "" if market.display_div == 1 else " (in $)"
    word = "acquisto" if side == "BUY" else "vendita"
    return "aperta", (f"{market.key} {word} {plan.size} a {trade['entry_ig']}{unit}; stop {trade['stop_ig']}, "
                      f"target {trade['target_ig']}; margine circa {plan.margin_eur:.1f} € su "
                      f"capitale libero {free:.1f} €")


def _giorni_di_borsa(st: dict, trade: dict, now: datetime) -> int | None:
    """Barre giornaliere complete con data successiva a quella dell'apertura, come nel backtest.
    None se la cache non ha le barre dello strumento."""
    entry = _ig_state(st)["bars"].get(trade["key"])
    if not entry or not entry.get("time"):
        return None
    entry_day = (_utc(trade["opened_at"]) or now).date()
    done = completed_daily(_cached_bars(entry, trade["key"]), now)
    return sum(1 for t in done.time if t.date() > entry_day)


def _chiudi_a_tempo(client: IGExec, st: dict, trade: dict, now: datetime) -> None:
    """Chiede a IG di chiudere a mercato una posizione arrivata alla scadenza.
    La chiusura è riuscita solo quando la posizione sparisce da IG (vedi maintain)."""
    body = {"dealId": trade["dealId"], "direction": "SELL" if trade["direction"] == "BUY" else "BUY",
            "size": trade["size"], "orderType": "MARKET"}
    try:
        reference = client.close_position(body)
    except IGAPIError as exc:
        _log(st, now, "chiusura_non_riuscita", motivo="tempo", errore=str(exc), **_posizione(trade))
        return
    try:
        confirm = client.confirm(reference) if reference else {}
    except IGAPIError:
        confirm = {}
    if confirm.get("dealStatus") == "REJECTED":
        _log(st, now, "chiusura_non_riuscita", motivo="tempo",
             errore=confirm.get("reason") or "motivo non indicato", **_posizione(trade))
        return
    trade["chiusura_tentata"] = True
    _log(st, now, "chiusura_richiesta", motivo="tempo", **_posizione(trade))


def maintain(client: IGExec, st: dict, now: datetime, emit: Callable[[str], None]) -> None:
    """Aggiorna le posizioni: chiude a tempo quelle scadute, registra chiuse da stop, target o tempo."""
    ig = _ig_state(st)
    trades = ig["trades"]
    if trades:
        open_deals = {d["dealId"] for d in client.open_deals()}
        kept = []
        for trade in trades:
            age = now - (_utc(trade["opened_at"]) or now)
            if trade.get("dealId") is None:
                try:
                    trade["dealId"] = client.confirm(trade["dealReference"]).get("dealId")
                except IGAPIError:
                    trade["dealId"] = None
            if trade.get("dealId") is None:
                if age > PENDING_DEAL_AFTER:
                    emit(f"IG demo · {trade['key']}: ordine senza conferma, riga scartata")
                    _log(st, now, "ordine_senza_conferma", **_posizione(trade))
                else:
                    kept.append(trade)
                continue
            if trade["dealId"] in open_deals:
                giorni = _giorni_di_borsa(st, trade, now)
                if giorni is not None and giorni >= strategy.MAX_DAYS:
                    _chiudi_a_tempo(client, st, trade, now)
                kept.append(trade)
                continue
            if age <= PENDING_DEAL_AFTER:
                kept.append(trade)   # appena aperta: IG può mostrarla in ritardo
                continue
            if trade.get("chiusura_tentata"):
                emit(f"IG demo · {trade['key']} {trade['direction']}: chiusa a mercato dopo "
                     f"{strategy.MAX_DAYS} giorni di borsa (prezzo di ingresso {trade['entry_ig']})")
                _log(st, now, "chiusura", motivo="tempo", **_posizione(trade))
            else:
                emit(f"IG demo · {trade['key']} {trade['direction']}: posizione chiusa da stop o target "
                     f"(prezzo di ingresso {trade['entry_ig']})")
                _log(st, now, "chiusura", motivo="stop o target", **_posizione(trade))
        trades[:] = kept
    refresh_ledger(client, st, now)


def _dati_mancanti(st: dict, now: datetime, market: IGMarket, exc: Exception) -> None:
    """Registra una volta al giorno che IG non fornisce le barre di uno strumento, con il motivo."""
    ig = _ig_state(st)
    giorno = now.strftime("%Y-%m-%d")
    if ig["dati_mancanti"].get(market.key) != giorno:
        ig["dati_mancanti"][market.key] = giorno
        _log(st, now, "valutazione", mercato=market.key, esito="dati IG non disponibili", motivo=str(exc))


def run_pass(now: datetime, st: dict, eurusd: float | None, emit: Callable[[str], None],
             client_factory: Callable[[dict], IGExec] = IGExec) -> None:
    """Un passaggio del bot: aggiorna, valuta le barre nuove, apre gli ordini."""
    cfg = exec_config()
    if cfg is None:
        return
    client = client_factory(cfg)
    try:
        client.login()
    except IGAPIError as exc:
        log.error("[IG] login non riuscito: %s", exc)
        return
    maintain(client, st, now, emit)
    ig = _ig_state(st)
    for market in MARKETS.values():
        try:
            bars = refresh_bars(client, st, market, now)
        except IGPermessoError as exc:
            # Permesso del conto, non un guasto: niente ERROR a ogni giro, il motivo va nel registro una volta al giorno.
            _dati_mancanti(st, now, market, exc)
            continue
        except IGAPIError as exc:
            log.error("[IG] barre %s non disponibili: %s", market.key, exc)
            _dati_mancanti(st, now, market, exc)
            continue
        if bars is None or len(bars) < strategy.MIN_BARS:
            continue
        done = completed_daily(bars, now)
        if not len(done):
            continue
        bar_id = done.time[-1].strftime("%Y-%m-%d")
        if ig["last_eval"].get(market.key) == bar_id:
            continue
        setup = strategy.evaluate(done)
        _log(st, now, "valutazione", mercato=market.key, barra=bar_id, chiusura_barra=float(done.close[-1]),
             direzione=setup.direction if setup else None, tipo_segnale=setup.kind if setup else None)
        if not setup:
            ig["last_eval"][market.key] = bar_id
            ig["waiting"].pop(market.key, None)
            continue
        libero = _free_eur(st)
        info: dict = {}
        try:
            outcome, text = execute(client, st, market, setup, eurusd, now, info=info)
        except IGAPIError as exc:
            log.error("[IG] ordine %s non inviato: %s", market.key, exc)
            outcome, text = "attesa", f"{market.key}: errore IG ({exc})"
        if outcome == "attesa":
            if ig["waiting"].get(market.key) != bar_id:
                ig["waiting"][market.key] = bar_id
                emit(f"IG demo · segnale {setup.direction} {text}; riprovo al prossimo giro")
                _log(st, now, "ordine", **_segnale(market, bar_id, setup), **info, esito="attesa", motivo=text)
            continue
        ig["last_eval"][market.key] = bar_id
        ig["waiting"].pop(market.key, None)
        emit(f"IG demo · segnale {setup.direction} ({setup.kind}) {'eseguito' if outcome == 'aperta' else 'non eseguito'}: "
             f"{text}")
        if outcome == "aperta":
            _log(st, now, "ordine", **{**_segnale(market, bar_id, setup), **_posizione(ig["trades"][-1]),
                                       **info, "esito": "aperta", "testo": text,
                                       "capitale_libero_eur": round(libero, 2)})
        else:
            _log(st, now, "ordine", **_segnale(market, bar_id, setup), **info, esito="non eseguita",
                 motivo=text, capitale_libero_eur=round(libero, 2))
    try:
        weekend_registro.run_pass(now, st, client)   # solo registrazione dei mercati weekend: nessun ordine
    except Exception:  # noqa: BLE001 — il registro non deve fermare il bot IG
        log.exception("[IG] registro weekend non aggiornato")
    try:
        orario_registro.run_pass(now, st, client)   # solo registrazione di oro e Nasdaq su barre orarie: nessun ordine
    except Exception:  # noqa: BLE001 — il registro non deve fermare il bot IG
        log.exception("[IG] registro orario non aggiornato")
