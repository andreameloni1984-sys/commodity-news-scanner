"""Ciclo del bot (eseguito ogni ora da GitHub Actions): python -m cfdbot.main [--dry-run]

1. Segue le posizioni aperte: avvisa se è stato toccato stop o take profit, o se sono passati 5 giorni.
2. Su ogni nuova barra giornaliera chiusa cerca nuovi segnali (al massimo una posizione per strumento).
3. Una volta al giorno invia un riepilogo.
"""
from __future__ import annotations

import argparse
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Callable

from . import crypto, daytrade_registro, ict, ig_prezzi, ig_trade, indicators, messages, notify, rebound, report_card, strategy, vol_alert
from . import sputnik_context
from . import state as state_mod
from .data import Bars, DataError, completed_daily, fetch
from .instruments import BY_KEY, INSTRUMENTS, Instrument

log = logging.getLogger("cfdbot")

MAX_PRICE_AGE = timedelta(hours=3)   # prezzo più vecchio = mercato chiuso, niente nuovi segnali
MAX_CHASE_ATR = 1.0                  # se il prezzo è già scappato di oltre 1 ATR, il segnale si salta
SUMMARY_HOUR_UTC = int(os.getenv("SUMMARY_HOUR_UTC", "6"))

Fetcher = Callable[..., Bars]


def _config() -> tuple[float | None, float]:
    def num(name: str) -> float | None:
        try:
            v = float(os.getenv(name, "").replace(",", "."))
            return v if v > 0 else None
        except ValueError:
            return None
    return num("ACCOUNT_SIZE"), num("RISK_PCT") or 1.0


# EUR/USD escluso di default: nel backtest di 10 anni perde in tutte le varianti di stop/target
# (da -4R a -8R). Si può riattivare con CFD_INSTRUMENTS=oro,wti,sp500,nasdaq,eurusd.
DEFAULT_INSTRUMENTS = ("oro", "wti", "sp500", "nasdaq", "argento", "eni", "brent")


def enabled_instruments() -> list[Instrument]:
    raw = os.getenv("CFD_INSTRUMENTS", "").strip()
    if not raw:
        return [BY_KEY[k] for k in DEFAULT_INSTRUMENTS]
    return [BY_KEY[k.strip()] for k in raw.split(",") if k.strip() in BY_KEY]


def stats(st: dict) -> dict:
    closed = st["closed"]
    n = len(closed)
    return {"n": n, "win": (sum(1 for c in closed if c["r"] > 0) / n) if n else 0.0,
            "total": sum(c["r"] for c in closed)}


def size_position(entry: float, stop: float, eurusd: float | None, currency: str = "USD") -> dict:
    account, risk_pct = _config()
    fx = 1.0 if currency == "EUR" else eurusd
    if not account or not fx:
        return {"risk_pct": risk_pct, "risk_eur": None, "units": None, "unit_risk_eur": None}
    risk_eur = account * risk_pct / 100
    per_unit_eur = abs(entry - stop) / fx
    units = risk_eur / per_unit_eur
    return {"risk_pct": risk_pct, "risk_eur": round(risk_eur, 2), "units": round(units, 4),
            "unit_risk_eur": round(per_unit_eur, 2), "notional_eur": round(units * entry / fx, 2)}


def _update_target(inst: Instrument, pos: dict, daily: Bars | None = None) -> None:
    """Posizioni aperte prima delle regole attuali: take profit 2 a 2 ATR e take profit 1 calcolato."""
    atr = pos.get("atr")
    if not atr:
        return
    s = 1 if pos["direction"] == "LONG" else -1
    if abs(pos.get("target_dist", 0) - 3 * atr) <= 0.01 * atr:
        pos["target"] = round(pos["entry"] + s * strategy.TARGET_ATR * atr, inst.decimals)
        pos["target_dist"] = round(strategy.TARGET_ATR * atr, inst.decimals)
    if "target1" not in pos and "tp1_checked" not in pos and daily is not None:
        pos["tp1_checked"] = True
        opened = datetime.fromisoformat(pos["opened_at"]).date()
        n = sum(1 for t in daily.time if t.date() < opened)
        t1 = strategy.swing_target(daily.upto(n), pos["direction"], pos["entry"], atr) if n else None
        if t1 is not None and abs(t1 - pos["entry"]) < pos["target_dist"]:
            pos["target1"] = round(t1, inst.decimals)
            pos["target1_dist"] = round(abs(t1 - pos["entry"]), inst.decimals)


def manage_open(inst: Instrument, pos: dict, daily: Bars, hourly: Bars | None, now: datetime) -> dict | None:
    """Restituisce la posizione chiusa (con exit/r) oppure None se resta aperta.

    Se il prezzo tocca per la prima volta il take profit 1 segna pos["tp1_hit_at"]."""
    _update_target(inst, pos, daily)
    entry_t = datetime.fromisoformat(pos["opened_at"])
    s = 1 if pos["direction"] == "LONG" else -1
    exit_price = reason = None
    tp1 = None   # cosa è successo prima per il take profit 1: "target1" o "stop"
    if hourly:
        for t, hi, lo in zip(hourly.time, hourly.high, hourly.low):
            if t < entry_t - timedelta(hours=1):
                continue
            if (lo <= pos["stop"]) if s > 0 else (hi >= pos["stop"]):
                exit_price, reason = pos["stop"], "stop"
                tp1 = tp1 or "stop"
                break
            if pos.get("target1") and tp1 is None and ((hi >= pos["target1"]) if s > 0 else (lo <= pos["target1"])):
                tp1 = "target1"
                pos.setdefault("tp1_hit_at", t.isoformat())
            if (hi >= pos["target"]) if s > 0 else (lo <= pos["target"]):
                exit_price, reason = pos["target"], "target"
                break
    if reason is None:
        days = sum(1 for t in completed_daily(daily, now).time if t.date() > entry_t.date())
        if days >= strategy.MAX_DAYS:
            exit_price, reason = daily.last_price, "tempo"
    if reason is None:
        return None
    risk = abs(pos["entry"] - pos["stop"])
    r = (exit_price - pos["entry"]) * s / risk
    done = {**pos, "exit": exit_price, "exit_reason": reason, "r": round(r, 2), "closed_at": now.isoformat()}
    if pos.get("target1"):
        # risultato se si fosse usciti al take profit 1 (stessi stop e scadenza)
        done["r_tp1"] = round(pos["target1_dist"] / risk if tp1 == "target1" else r, 2)
    return done


TRAIL_ATR = 3.0   # stop mobile: segue il prezzo a 3 ATR (test 10 anni: +51R contro +41R del take profit a 2 ATR)
# "Lascia correre" (in osservazione, dicembre 2026): niente take profit, stop mobile a 4 ATR, fino a 20 giorni.
# Test 10 anni con spread e interessi: +140R contro +77R delle regole attuali, migliore in entrambe le metà.
RUN_TRAIL_ATR = 4.0
RUN_MAX_DAYS = 20


def _virtual_trail(pos: dict, daily: Bars, hourly: Bars | None, now: datetime,
                   trail_atr: float, max_days: int) -> float | None:
    """Risultato in R di un'uscita con stop mobile e senza take profit (stesso ingresso e stop iniziale,
    uscita a tempo dopo max_days giorni di borsa). None finché l'operazione virtuale è aperta."""
    if not hourly or not pos.get("atr"):
        return None
    entry_t = datetime.fromisoformat(pos["opened_at"])
    s = 1 if pos["direction"] == "LONG" else -1
    risk = abs(pos["entry"] - pos["stop"])
    stop, best = pos["stop"], pos["entry"]
    bars = completed_daily(daily, now)
    after = [(t, c) for t, c in zip(bars.time, bars.close) if t.date() > entry_t.date()]
    end_t = after[max_days - 1][0] + timedelta(days=1) if len(after) >= max_days else None
    for t, hi, lo in zip(hourly.time, hourly.high, hourly.low):
        if t < entry_t - timedelta(hours=1):
            continue
        if end_t and t >= end_t:
            break
        if (lo <= stop) if s > 0 else (hi >= stop):
            return round((stop - pos["entry"]) * s / risk, 2)
        best = max(best, hi) if s > 0 else min(best, lo)
        trail = best - s * trail_atr * pos["atr"]
        if (trail - stop) * s > 0:
            stop = trail
    if end_t:
        return round((after[max_days - 1][1] - pos["entry"]) * s / risk, 2)
    return None


def trail_result(pos: dict, daily: Bars, hourly: Bars | None, now: datetime) -> float | None:
    """Stop mobile a 3 ATR al posto del take profit fisso, uscita al massimo dopo 5 giorni."""
    return _virtual_trail(pos, daily, hourly, now, TRAIL_ATR, strategy.MAX_DAYS)


def run_result(pos: dict, daily: Bars, hourly: Bars | None, now: datetime) -> float | None:
    """«Lascia correre»: stop mobile a 4 ATR, nessun take profit, uscita al massimo dopo 20 giorni."""
    return _virtual_trail(pos, daily, hourly, now, RUN_TRAIL_ATR, RUN_MAX_DAYS)


def _update_virtual(c: dict, daily: Bars, hourly: Bars | None, now: datetime) -> None:
    """Aggiorna i risultati virtuali ancora in corso di una posizione già chiusa dal bot."""
    if c.get("trail_pending"):
        r = trail_result(c, daily, hourly, now)
        if r is not None:
            c["r_trail"] = r
            c.pop("trail_pending", None)
    if c.get("run_pending"):
        r = run_result(c, daily, hourly, now)
        if r is not None:
            c["r_run"] = r
            c.pop("run_pending", None)


def new_signal(inst: Instrument, daily: Bars, now: datetime, eurusd: float | None) -> tuple[dict | None, str]:
    bars = completed_daily(daily, now)
    setup = strategy.evaluate(bars)
    if not setup:
        return None, "nessun setup"
    price = daily.last_price
    if price is None or daily.last_price_time is None or now - daily.last_price_time > MAX_PRICE_AGE:
        return None, "mercato chiuso"
    s = 1 if setup.direction == "LONG" else -1
    if (price - setup.reference) * s > MAX_CHASE_ATR * setup.atr:
        return None, "prezzo già scappato"
    stop, target = strategy.levels(setup.direction, price, setup.atr)
    if (price - stop) * s <= 0:
        return None, "livelli non validi"
    target1 = strategy.swing_target(bars, setup.direction, price, setup.atr)
    if target1 is not None and abs(target1 - price) >= abs(target - price):
        target1 = None   # più lontano del take profit del bot: sarebbe un doppione
    pos = {
        "key": inst.key, "direction": setup.direction, "kind": setup.kind,
        "entry": round(price, inst.decimals), "stop": round(stop, inst.decimals), "target": round(target, inst.decimals),
        "stop_dist": round(abs(price - stop), inst.decimals), "target_dist": round(abs(target - price), inst.decimals),
        "atr": setup.atr, "reasons": setup.reasons, "opened_at": now.isoformat(), "source": daily.source,
        **size_position(price, stop, eurusd, inst.currency), "observation": inst.observation,
    }
    if target1 is not None:
        pos.update({"target1": round(target1, inst.decimals), "target1_dist": round(abs(target1 - price), inst.decimals)})
    return pos, "segnale"


BIG_MOVE_ATR = 2.5   # movimento del giorno oltre 2,5 volte l'ATR: avviso informativo


def check_big_move(inst: Instrument, daily: Bars, now: datetime, st: dict, emit: Callable[[str], None]) -> None:
    """Avvisa una volta al giorno per strumento se il prezzo si muove in modo eccezionale."""
    bars = completed_daily(daily, now)
    price = daily.last_price
    if (len(bars) < 20 or price is None or daily.last_price_time is None
            or now - daily.last_price_time > MAX_PRICE_AGE):
        return
    atr = indicators.atr(bars.high, bars.low, bars.close)
    prev = bars.close[-1]
    if not atr or prev <= 0:
        return
    move = price - prev
    ratio = abs(move) / atr
    today = now.strftime("%Y-%m-%d")
    seen = st.setdefault("big_moves", {})
    if ratio < BIG_MOVE_ATR or seen.get(inst.key) == today:
        return
    seen[inst.key] = today
    pos = st["open"].get(inst.key)
    emit(messages.big_move(inst, move, prev, price, ratio, pos["direction"] if pos else None))


def trend_row(inst: Instrument, daily: Bars, now: datetime) -> str:
    t = strategy.trend(completed_daily(daily, now))
    label = {1: "🟢 rialzista", -1: "🔴 ribassista", 0: "⚪ laterale"}[t]
    return f"{inst.name}: {label} · {messages.f(daily.last_price, inst.decimals)}"


def run(now: datetime | None = None, dry_run: bool = False, fetcher: Fetcher = fetch,
        sender: Callable[[str], bool] = notify.send, st: dict | None = None,
        context_fetcher: Callable[[], dict | None] | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    st = st if st is not None else state_mod.load()
    out: list[str] = []

    def emit(text: str) -> None:
        out.append(text)

    eurusd = None
    try:
        eurusd = fetcher("EURUSD=X", range_="5d", interval="1d").last_price
    except DataError as exc:
        log.warning("Cambio EUR/USD non disponibile: %s", exc)

    rows = []
    dailies: dict[str, Bars] = {}
    sputnik_ctx: dict | None = None   # scaricato solo se serve (quando c'è un nuovo segnale)
    for inst in enabled_instruments():
        try:
            daily = fetcher(inst.yahoo, range_="2y", interval="1d")
        except DataError as exc:
            log.warning("%s: %s", inst.name, exc)
            rows.append(f"{inst.name}: dati non disponibili")
            errors = st.setdefault("errors", {})
            errors["dati mancanti"] = errors.get("dati mancanti", 0) + 1
            continue
        rows.append(trend_row(inst, daily, now))
        check_big_move(inst, daily, now, st, emit)
        dailies[inst.key] = daily

        if inst.key in rebound.KEYS and os.getenv("CFD_REBOUND", "1").strip() != "0":
            rb = st.setdefault("rebound", {})
            for part, empty in (("open", {}), ("closed", []), ("last_eval", {})):
                rb.setdefault(part, empty)
            rb_hourly = None
            if inst.key in rb["open"]:
                try:
                    rb_hourly = fetcher(inst.yahoo, range_="1mo", interval="1h")
                except DataError:
                    rb_hourly = None
            rebound.process(inst, daily, rb_hourly, now, rb,
                            lambda entry, stop: size_position(entry, stop, eurusd), emit)

        pos = st["open"].get(inst.key)
        pending = [c for c in st["closed"] if c.get("key") == inst.key
                   and (c.get("trail_pending") or c.get("run_pending"))]
        hourly = None
        if pos or pending:
            try:   # 3 mesi: l'uscita virtuale «lascia correre» può durare fino a 20 giorni di borsa
                hourly = fetcher(inst.yahoo, range_="3mo", interval="1h")
            except DataError:
                hourly = None
        for c in pending:   # uscite virtuali ancora "aperte" dopo che il bot ha chiuso
            _update_virtual(c, daily, hourly, now)
        if pos:
            done = manage_open(inst, pos, daily, hourly, now)
            if pos.get("tp1_hit_at") and not pos.get("tp1_notified"):
                pos["tp1_notified"] = True
                # niente avvisi su tocchi vecchi (es. posizioni aperte prima del take profit 1)
                if now - datetime.fromisoformat(pos["tp1_hit_at"]) <= timedelta(hours=3):
                    emit(messages.target1_hit(inst, pos))
            if done:
                done["tp1_notified"] = pos.get("tp1_notified", False)
                done["trail_pending"] = done["run_pending"] = True
                _update_virtual(done, daily, hourly, now)
                st["open"].pop(inst.key)
                st["closed"].append(done)
                emit(messages.closed(inst, done, stats(st)))
                log.info("%s chiusa: %s %+.2fR", inst.name, done["exit_reason"], done["r"])
            continue

        bars = completed_daily(daily, now)
        bar_id = bars.time[-1].strftime("%Y-%m-%d") if len(bars) else ""
        if st["last_eval"].get(inst.key) == bar_id:
            continue
        sig, why = new_signal(inst, daily, now, eurusd)
        log.info("%s: barra %s → %s", inst.name, bar_id, why)
        if why == "mercato chiuso":
            continue  # riprova quando il mercato riapre
        st["last_eval"][inst.key] = bar_id
        if sig:
            if sputnik_ctx is None:
                sputnik_ctx = (context_fetcher or sputnik_context.fetch)() or {}
            sig["sputnik"] = sputnik_context.annotate(inst.key, sig["direction"], sputnik_ctx or None, now)
            st["open"][inst.key] = sig
            emit(messages.new_signal(inst, sig))

    if not dry_run:
        try:
            ig_trade.run_pass(now, st, eurusd, emit)
        except Exception:  # noqa: BLE001 — il conto demo IG non deve fermare il bot paper
            log.exception("IG non eseguito")
        try:
            daytrade_registro.run_pass(now, st)   # solo registrazione: nessun messaggio
        except Exception:  # noqa: BLE001 — il registro non deve fermare il bot paper
            log.exception("registro day trade non eseguito")

    today = now.strftime("%Y-%m-%d")
    if now.hour >= SUMMARY_HOUR_UTC and st.get("last_summary") != today and now.weekday() < 5:
        open_lines = [f"{BY_KEY[k].name} {p['direction']} da {messages.f(p['entry'], BY_KEY[k].decimals)} "
                      f"(stop {messages.f(p['stop'], BY_KEY[k].decimals)}, target {messages.f(p['target'], BY_KEY[k].decimals)})"
                      for k, p in st["open"].items() if k in BY_KEY]
        emit(messages.daily_summary(rows, open_lines, stats(st)))
        st["last_summary"] = today

    if os.getenv("ICT", "1").strip() != "0":
        try:
            ict.process(now, fetcher, st, lambda entry, stop: size_position(entry, stop, eurusd), emit,
                        dailies=dailies)
        except Exception as exc:  # noqa: BLE001 — il modello in osservazione non deve fermare il bot
            log.warning("ICT non eseguito: %s", exc)

    if os.getenv("CFD_CRYPTO", "1").strip() != "0":
        account, risk_pct = _config()
        crypto.process(now, fetcher, st, eurusd, account, risk_pct, emit)

    if vol_alert.due(st, now) and dailies:
        text = vol_alert.build(dailies, now, fetcher)
        if text:
            emit(text)
        vol_alert.mark_sent(st, now)

    if report_card.due(st, now):
        emit(report_card.build(st, now))
        report_card.mark_sent(st, now)

    queue = st["outbox"] + out
    st["outbox"] = []
    for text in queue:
        if dry_run:
            print("\n" + "=" * 60 + "\n" + text)
        elif not sender(text):
            st["outbox"].append(text)
            errors = st.setdefault("errors", {})
            errors["invii Telegram falliti"] = errors.get("invii Telegram falliti", 0) + 1
    if st["outbox"]:
        log.warning("%d messaggi non inviati, riprovo al prossimo giro", len(st["outbox"]))
    return st


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    p = argparse.ArgumentParser()
    p.add_argument("--dry-run", action="store_true", help="stampa i messaggi senza inviarli né salvare lo stato")
    args = p.parse_args()
    dry = args.dry_run or not notify.configured()
    if dry and not args.dry_run:
        log.warning("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID non impostati: anteprima senza invio e senza salvare lo stato")
    # Prezzi recenti da IG solo nel giro reale con il trading IG acceso; in anteprima resta Yahoo.
    fetcher = fetch if dry else ig_prezzi.fetcher_per_il_bot(fetch)
    st = run(dry_run=dry, st=state_mod.load() if not dry else state_mod.empty(), fetcher=fetcher)
    if not dry:
        state_mod.save(st)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
