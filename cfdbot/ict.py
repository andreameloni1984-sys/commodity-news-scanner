"""Modello ICT "market maker" (in osservazione): avvisa quando trova il setup sugli strumenti di Gagarin.

Regole (dal video ICT sul "market maker buy/sell model"), su candele da 15 minuti, ora di New York:
1. presa di liquidità: il prezzo va sotto il minimo di ieri (LONG) o sopra il massimo di ieri (SHORT);
2. cambio di struttura (market structure shift): poi una candela chiude oltre l'ultimo massimo
   (o minimo) delle 3 candele prima della presa di liquidità;
3. fair value gap nella gamba della rottura: tre candele con un "buco" fra la prima e la terza;
4. ingresso quando il prezzo torna nel gap; stop oltre l'estremo toccato; obiettivo 1 = 2R,
   obiettivo 2 = proiezione −2 deviazioni standard della gamba (inversione → rottura);
5. solo fra le 3:00 e le 12:00 di New York (9:00-18:00 italiane), chiusura entro le 16:00 (22:00 italiane).
Per gli indici segnala anche la divergenza SMT (Nasdaq, S&P 500, Dow: uno fa il nuovo minimo, gli altri no).

Test (vedi ricerca): sui 2 anni orari intorno a 0R, sui 15 minuti negativo; per questo è solo in
osservazione e il pagellino lo misura a parte. ICT=0 lo spegne.
"""
from __future__ import annotations

import logging
from datetime import datetime, time, timedelta
from typing import Callable
from zoneinfo import ZoneInfo

from .data import DataError

log = logging.getLogger("cfdbot.ict")
NY = ZoneInfo("America/New_York")
START, LAST_ENTRY, END = time(3, 0), time(12, 0), time(16, 0)
BAR_MIN = 15
MAX_DELAY = timedelta(minutes=60)
MAX_SWEEP_TO_MSS = timedelta(hours=2)   # il cambio di struttura deve arrivare entro 2 ore dalla presa di liquidità

# chiave → (nome, simbolo dati intraday, nome CFD Trading 212, decimali, spread in punti)
MARKETS = {
    "oro": ("Oro", "GC=F", "Gold", 2, 0.4),
    "wti": ("Petrolio WTI", "CL=F", "Oil (WTI)", 2, 0.03),
    "sp500": ("S&P 500", "ES=F", "US 500", 1, 0.7),
    "nasdaq": ("Nasdaq 100", "NQ=F", "US 100", 1, 2.0),
}
SMT_GROUP = {"sp500": "ES=F", "nasdaq": "NQ=F", "dow": "YM=F"}
# CFD Trading 212 su prezzo spot o su un altro contratto: il future (dati del bot) può valere diversamente
# (oro: future ~20-40 $ sopra lo spot). Per questi il messaggio dà le distanze dal prezzo attuale.
BASIS_RISK = {"oro", "wti"}


def _f(x: float, d: int) -> str:
    return f"{x:,.{d}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def day_bars(bars, minutes: int = BAR_MIN) -> dict:
    """giorno di New York → candele [ora NY, apertura, massimo, minimo, chiusura] da `minutes` minuti."""
    days: dict = {}
    for t, o, h, l, c in zip(bars.time, bars.open, bars.high, bars.low, bars.close):
        tl = t.astimezone(NY)
        if tl.weekday() >= 5:
            continue
        slot = (tl.hour * 60 + tl.minute) // minutes * minutes
        key = time(slot // 60, slot % 60)
        day = days.setdefault(tl.date(), {})
        if key not in day:
            day[key] = [key, o, h, l, c]
        else:
            b = day[key]
            b[2], b[3], b[4] = max(b[2], h), min(b[3], l), c
    return {d: [v[k] for k in sorted(v)] for d, v in days.items()}


def find_setup(prev: list, bars: list, side: int) -> dict | None:
    """Setup del giorno (side 1 = LONG, -1 = SHORT) oppure None. Usa solo candele chiuse."""
    pdh, pdl = max(b[2] for b in prev), min(b[3] for b in prev)
    bars = [b for b in bars if START <= b[0] < END]
    sweep = next((i for i, b in enumerate(bars) if (b[3] < pdl if side > 0 else b[2] > pdh)), None)
    if sweep is None or sweep < 3:
        return None
    ref = max(b[2] for b in bars[sweep - 3:sweep]) if side > 0 else min(b[3] for b in bars[sweep - 3:sweep])
    extreme = bars[sweep][3] if side > 0 else bars[sweep][2]
    mss = None
    deadline = datetime.combine(datetime(2000, 1, 3), bars[sweep][0]) + MAX_SWEEP_TO_MSS
    for i in range(sweep, len(bars)):
        if datetime.combine(datetime(2000, 1, 3), bars[i][0]) > deadline:
            break   # troppo tempo dopo la presa di liquidità: nel video i due passaggi sono vicini
        extreme = min(extreme, bars[i][3]) if side > 0 else max(extreme, bars[i][2])
        if (bars[i][4] > ref) if side > 0 else (bars[i][4] < ref):
            mss = i
            break
    if mss is None or bars[mss][0] > LAST_ENTRY:
        return None
    fvg = third = None
    for i in range(sweep, min(mss + 1, len(bars) - 2)):
        a, c = bars[i], bars[i + 2]
        if side > 0 and c[3] > a[2]:
            fvg, third = (a[2], c[3]), i + 2
        if side < 0 and c[2] < a[3]:
            fvg, third = (c[2], a[3]), i + 2
    if fvg is None:
        return None
    entry = fvg[1] if side > 0 else fvg[0]          # bordo del gap toccato per primo al ritorno
    leg_end = bars[mss][2] if side > 0 else bars[mss][3]
    leg = abs(leg_end - extreme)
    return {"side": side, "level": pdl if side > 0 else pdh, "sweep_at": bars[sweep][0].strftime("%H:%M"),
            "mss_at": bars[mss][0].strftime("%H:%M"), "ready_after": max(mss, third),
            "fvg": fvg, "entry": entry, "extreme": extreme, "leg_end": leg_end, "sd2": leg_end + side * 2 * leg}


def smt_note(key: str, side: int, day, days_by: dict) -> str:
    """Divergenza SMT fra Nasdaq, S&P 500 e Dow per gli indici, oppure ''."""
    if key not in ("sp500", "nasdaq") or len(days_by) < 2:
        return ""
    took = {}
    for name, days in days_by.items():
        prev = [d for d in days if d < day]
        if day not in days or not prev:
            return ""
        p = days[max(prev)]
        lvl = min(b[3] for b in p) if side > 0 else max(b[2] for b in p)
        took[name] = any((b[3] < lvl) if side > 0 else (b[2] > lvl) for b in days[day] if START <= b[0] < END)
    if all(took.values()) or not any(took.values()):
        return ""
    labels = {"sp500": "S&P 500", "nasdaq": "Nasdaq", "dow": "Dow"}
    strong_keys = [k for k, v in took.items() if not v]
    weak_keys = [k for k, v in took.items() if v]
    def names(keys):
        n = [labels[k] for k in keys]
        return n[0] if len(n) == 1 else ", ".join(n[:-1]) + " e " + n[-1]
    verb = "ha" if len(weak_keys) == 1 else "hanno"
    what = "nuovo minimo" if side > 0 else "nuovo massimo"
    head = f"Divergenza SMT: {names(weak_keys)} {verb} fatto il {what}, {names(strong_keys)} no"
    if key in strong_keys:
        return f"✅ {head}: è l'indice che il video consiglia di operare"
    return f"⚠️ {head}: il video consiglia di operare {names(strong_keys)}, non questo indice (setup più debole)"


def evaluate(alert: dict, bars: list) -> dict | None:
    """Esito dell'avviso sulle candele dopo il setup: None finché non è concluso.

    Tiene anche la cronologia in alert: "fill_at" (ora NY dell'ingresso) e "live" (stato in corso)."""
    side, entry, stop, t1 = alert["side"], alert["entry"], alert["stop"], alert["target1"]
    risk = abs(entry - stop)
    later = [b for b in bars if b[0] > time.fromisoformat(alert["ready_at"]) and b[0] < END]
    filled = False
    for t, o, h, l, c in later:
        if not filled:
            if t > LAST_ENTRY:
                return {"result": "non entrato", "r": 0.0}
            if (h >= t1) if side > 0 else (l <= t1):
                return {"result": "scappato senza ritorno", "r": 0.0}   # obiettivo toccato prima dell'ingresso
            if (l <= entry) if side > 0 else (h >= entry):
                filled = True
                alert.setdefault("fill_at", t.isoformat())
                if (l <= stop) if side > 0 else (h >= stop):
                    return {"result": "stop", "r": -1.0}
            continue
        if (l <= stop) if side > 0 else (h >= stop):
            return {"result": "stop", "r": -1.0}
        if (h >= t1) if side > 0 else (l <= t1):
            return {"result": "obiettivo 2R", "r": 2.0}
    if later:
        alert["last_price"] = later[-1][4]
    return None if not later or later[-1][0] < time(15, 45) else (
        {"result": "chiuso a fine giornata", "r": round((later[-1][4] - entry) * side / risk, 2)} if filled
        else {"result": "non entrato", "r": 0.0})


def _calendar() -> list:
    from .briefing import fetch_calendar
    return fetch_calendar()


def trend_note(side: int, daily, now: datetime) -> tuple[int | None, str]:
    """Il setup va a favore o contro il trend giornaliero di Gagarin (il video preferisce a favore)."""
    if daily is None:
        return None, ""
    from . import strategy
    from .data import completed_daily
    t = strategy.trend(completed_daily(daily, now))
    if t == side:
        return t, "📈 A favore del trend giornaliero (il video lo preferisce)"
    if t == -side:
        return t, "⚠️ Contro il trend giornaliero: il video consiglia di seguire il quadro più grande"
    return t, "⚪ Trend giornaliero laterale"


def news_note(day, mss_at: str, calendar: list) -> str:
    """Dato USA uscito vicino alla candela del cambio di struttura: possibile movimento da notizia."""
    from .briefing import _when
    start = datetime.combine(day, time.fromisoformat(mss_at), NY)
    lo, hi = start - timedelta(minutes=15), start + timedelta(minutes=BAR_MIN + 5)
    hits = []
    for e in calendar or []:
        t = _when(e)
        # qualsiasi dato USA, anche di impatto basso: basta poco per creare una rottura "da notizia"
        if t and e.get("country") == "USD" and "speaks" not in str(e.get("title", "")).lower() and lo <= t <= hi:
            rank = {"High": 0, "Medium": 1}.get(e.get("impact"), 2)
            hits.append((rank, t, f"«{e.get('title', '')}» ({t.astimezone(ZoneInfo('Europe/Rome')):%H:%M})"))
    if not hits:
        return ""
    hits.sort(key=lambda h: (h[0], h[1]))
    shown = [h[2] for h in hits[:3]]
    more = f" e altri {len(hits) - 3} dati" if len(hits) > 3 else ""
    return ("⚠️ La rottura è avvenuta all'uscita di " + ", ".join(shown) + more
            + ": possibile movimento da notizia, non da accumulo")


def process(now: datetime, fetcher: Callable, st: dict, sizing: Callable[[float, float], dict],
            emit: Callable[[str], None], dailies: dict | None = None,
            calendar_fetcher: Callable[[], list] | None = None) -> None:
    ict = st.setdefault("ict", {})
    for part, empty in (("alerts", {}), ("closed", [])):
        ict.setdefault(part, empty)
    local = now.astimezone(NY)
    if local.weekday() >= 5:
        return
    data, sources = {}, {}
    for key, (name, sym, _, _, _) in MARKETS.items():
        try:
            raw = fetcher(sym, range_="5d", interval="5m")
            sources[key] = getattr(raw, "source", "yahoo")
            data[key] = day_bars(raw)
        except DataError as exc:
            log.warning("ICT %s: %s", name, exc)
    smt_days = {}
    for key, sym in SMT_GROUP.items():
        try:
            smt_days[key] = data[key] if key in data else day_bars(fetcher(sym, range_="5d", interval="5m"))
        except DataError:
            pass
    today = local.date()
    from . import messages
    # 1) esito degli avvisi aperti
    for akey, alert in list(ict["alerts"].items()):
        days = data.get(alert["key"])
        day = datetime.fromisoformat(alert["day"]).date()
        if not days or day not in days:
            if today > day:
                ict["alerts"].pop(akey)
            continue
        name, dec = MARKETS[alert["key"]][0], MARKETS[alert["key"]][3]
        out = evaluate(alert, days[day])
        if out is None and today > day:
            out = {"result": "non concluso", "r": 0.0}
        loud = not alert.get("silent")
        # aggiornamento: ingresso appena scattato (l'operazione è ancora aperta)
        if loud and alert.get("fill_at") and not alert.get("fill_notified") and (out is None or out["result"] != "stop"):
            alert["fill_notified"] = True
            emit(messages.ict_update(name, dec, alert, "fill"))
        if out:
            done = {**alert, **out, "closed_at": now.isoformat()}
            ict["alerts"].pop(akey)
            ict["closed"] = (ict["closed"] + [done])[-300:]
            if not loud:
                continue
            if out["result"] == "non entrato":
                emit(messages.ict_update(name, dec, alert, "expired"))
            elif out["result"] == "scappato senza ritorno":
                emit(messages.ict_update(name, dec, alert, "escaped"))
            else:
                emit(messages.ict_closed(name, done))
    # 2) nuovi setup di oggi
    calendar = None
    for key, days in data.items():
        if today not in days:
            continue
        prev = [d for d in days if d < today]
        if not prev:
            continue
        name, _, t212, dec, spread = MARKETS[key]
        # candele davvero chiuse: finite secondo l'orologio E già seguite da un'altra candela nei dati
        # (i dati arrivano in ritardo: l'ultima candela può essere ancora in formazione)
        complete = [b for b in days[today][:-1]
                    if datetime.combine(today, b[0], NY) + timedelta(minutes=BAR_MIN) <= local]
        for side in (1, -1):
            akey = f"{key}:{today.isoformat()}:{side}"
            if akey in ict["alerts"] or any(c.get("akey") == akey for c in ict["closed"]):
                continue
            setup = find_setup(days[max(prev)], complete, side)
            if not setup:
                continue
            stop = setup["extreme"] - side * spread
            entry = setup["entry"]
            risk = abs(entry - stop)
            if risk <= 0 or (entry - stop) * side <= 0:
                continue
            bars_in = [b for b in complete if START <= b[0] < END]
            trend_info = trend_note(side, (dailies or {}).get(key), now)
            if calendar is None:
                try:
                    calendar = (calendar_fetcher or _calendar)()
                except Exception:  # noqa: BLE001
                    calendar = []
            news = news_note(today, setup["mss_at"], calendar)
            ready = bars_in[setup["ready_after"]][0]
            late = local - (datetime.combine(today, ready, NY) + timedelta(minutes=BAR_MIN)) > MAX_DELAY
            alert = {"akey": akey, "key": key, "day": today.isoformat(), "side": side, "entry": round(entry, dec),
                     "stop": round(stop, dec), "target1": round(entry + side * 2 * risk, dec),
                     "target2": round(setup["sd2"], dec), "level": round(setup["level"], dec),
                     "fvg": [round(x, dec) for x in setup["fvg"]], "sweep_at": setup["sweep_at"],
                     "mss_at": setup["mss_at"], "ready_at": ready.isoformat(),
                     "stop_dist": round(risk, dec), "target_dist": round(2 * risk, dec),
                     "smt": smt_note(key, side, today, smt_days), "silent": late,
                     "now_price": round(complete[-1][4], dec), "basis_risk": key in BASIS_RISK and sources.get(key, "yahoo") == "yahoo",
                     "trend": trend_info[0], "trend_note": trend_info[1], "news": news,
                     **sizing(entry, stop)}
            ict["alerts"][akey] = alert
            if not late:   # setup trovato in ritardo (dati mancanti): solo misurato, niente avviso
                emit(messages.ict_signal(name, t212, dec, alert))
