"""Analisi a comando: scrivi "analizza oro" al bot e ricevi trend, livelli e stop/take profit pronti.

Non prevede niente: applica le stesse regole di Gagarin (trend con medie a 50 e 200 giorni,
rottura dei massimi/minimi a 20 giorni o ripresa dopo un pullback, stop 1,5 ATR, take profit
2 ATR) allo strumento richiesto, nel momento in cui lo chiedi.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from typing import Callable

from . import strategy
from .data import Bars, DataError, completed_daily, fetch
from .messages import f

# nome scritto dall'utente → (simbolo dati, nome, decimali, valuta, stato nel test 10 anni)
TESTED, OBSERVED, UNTESTED, FAILED = "tested", "observed", "untested", "failed"
CATALOG: dict[str, tuple[str, str, int, str, str]] = {
    "oro": ("GC=F", "Oro", 2, "USD", TESTED),
    "wti": ("CL=F", "Petrolio WTI", 2, "USD", TESTED),
    "sp500": ("^GSPC", "S&P 500", 1, "USD", TESTED),
    "nasdaq": ("^NDX", "Nasdaq 100", 1, "USD", TESTED),
    "bitcoin": ("BTC-USD", "Bitcoin", 0, "USD", TESTED),
    "ethereum": ("ETH-USD", "Ethereum", 2, "USD", TESTED),
    "argento": ("SI=F", "Argento", 3, "USD", OBSERVED),
    "brent": ("BZ=F", "Petrolio Brent", 2, "USD", OBSERVED),
    "eni": ("ENI.MI", "Eni", 3, "EUR", OBSERVED),
    "rame": ("HG=F", "Rame", 4, "USD", FAILED),
    "gas": ("NG=F", "Gas naturale", 3, "USD", FAILED),
    "platino": ("PL=F", "Platino", 2, "USD", FAILED),
    "dax": ("^GDAXI", "DAX", 1, "EUR", FAILED),
    "ftsemib": ("FTSEMIB.MI", "FTSE MIB", 0, "EUR", UNTESTED),
    "dowjones": ("^DJI", "Dow Jones", 1, "USD", UNTESTED),
    "eurusd": ("EURUSD=X", "EUR/USD", 5, "USD", FAILED),
}
ALIASES = {
    "gold": "oro", "xau": "oro", "petrolio": "wti", "oil": "wti", "crude": "wti",
    "s&p": "sp500", "s&p500": "sp500", "spx": "sp500", "us500": "sp500", "sp": "sp500",
    "ndx": "nasdaq", "us100": "nasdaq", "nasdaq100": "nasdaq", "btc": "bitcoin", "eth": "ethereum",
    "silver": "argento", "copper": "rame", "dow": "dowjones", "ftse": "ftsemib", "mib": "ftsemib",
    "eur/usd": "eurusd", "euro": "eurusd", "natgas": "gas",
}
STATUS_LINE = {
    TESTED: "✅ Regole di Gagarin testate su 10 anni per questo strumento.",
    OBSERVED: "🔬 Nel test 10 anni le regole funzionavano, ma lo strumento è ancora in osservazione.",
    FAILED: "⚠️ Su questo strumento nel test 10 anni le regole di Gagarin NON funzionavano: solo informazione.",
    UNTESTED: "⚠️ Strumento non testato con le regole di Gagarin: solo informazione.",
}
LEVERAGE = {"oro": 20, "sp500": 20, "nasdaq": 20, "dax": 20, "ftsemib": 20, "dowjones": 20, "eurusd": 30,
            "bitcoin": 2, "ethereum": 2, "wti": 10, "brent": 10, "argento": 10, "rame": 10,
            "gas": 10, "platino": 10}
_TICKER = re.compile(r"^[A-Za-z0-9.\-=^]{1,12}$")


RANKING_WORDS = {"classifica", "ranking", "classifica?"}
RANKED = ("oro", "wti", "brent", "sp500", "nasdaq", "argento", "eni", "bitcoin", "ethereum")


def _first_word(text: str) -> str:
    words = (text or "").strip().lower().split()
    return words[0].lstrip("/").split("@")[0] if words else ""


def is_command(text: str) -> bool:
    return _first_word(text) in {"analizza", "analisi", "analyze"} | RANKING_WORDS


def resolve(name: str) -> tuple[str, str, int, str, str] | None:
    key = name.strip().lower().replace(" ", "")
    key = ALIASES.get(key, key)
    if key in CATALOG:
        return CATALOG[key]
    if _TICKER.match(name.strip()):   # qualunque simbolo di borsa, es. NVDA, ENEL.MI
        sym = name.strip().upper()
        return sym, sym, 2, "EUR" if sym.endswith((".MI", ".DE", ".PA", ".AS")) else "USD", UNTESTED
    return None


def help_text() -> str:
    return ("📊 Scrivi «analizza» e il nome dello strumento, per esempio:\n"
            "analizza oro · analizza wti · analizza sp500 · analizza nasdaq · analizza bitcoin\n"
            "analizza argento · analizza brent · analizza eni\n"
            "Funziona anche con un simbolo di borsa: analizza NVDA, analizza ENEL.MI\n"
            "🏆 «classifica»: tutti gli strumenti di Gagarin, dal più vicino a un segnale al più lontano")


def _key_of(symbol: str) -> str:
    return next((k for k, v in CATALOG.items() if v[0] == symbol), "")


def analyze(name: str, now: datetime | None = None, fetcher: Callable[..., Bars] = fetch,
            account: float | None = None, risk_pct: float = 1.0, eurusd: float | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    found = resolve(name)
    if not found:
        return f"Non conosco «{name}». " + help_text()
    symbol, label, d, currency, status = found
    try:
        daily = fetcher(symbol, range_="2y", interval="1d")
    except DataError:
        return f"📊 {label}: dati non disponibili in questo momento (controlla il simbolo o riprova tra poco)."
    bars = completed_daily(daily, now)
    price = daily.last_price
    if len(bars) < strategy.MIN_BARS or not price:
        return f"📊 {label}: storico troppo corto per l'analisi."
    t = strategy.trend(bars)
    atr = strategy.ind.atr(bars.high, bars.low, bars.close)
    sma50, sma200 = strategy.ind.sma(bars.close, 50), strategy.ind.sma(bars.close, 200)
    hi20, lo20 = max(bars.high[-20:]), min(bars.low[-20:])
    setup = strategy.evaluate(bars)
    trend_txt = {1: "⬆️ rialzo (prezzo sopra le medie a 50 e 200 giorni)",
                 -1: "⬇️ ribasso (prezzo sotto le medie a 50 e 200 giorni)",
                 0: "↔️ laterale (nessun trend chiaro)"}[t]
    lines = [f"📊 {label.upper()} — {f(price, d)} {'€' if currency == 'EUR' else '$'}",
             f"Trend: {trend_txt}",
             f"Massimo 20 giorni: {f(hi20, d)} · minimo 20 giorni: {f(lo20, d)}",
             f"Media 50 giorni: {f(sma50, d)} · media 200 giorni: {f(sma200, d)}"]
    if setup:
        lines.append(f"🎯 Segnale secondo le regole di Gagarin (ultima chiusura): {setup.direction} "
                     f"({'rottura' if setup.kind == 'breakout' else 'ripresa dopo pullback'})")
    elif t:
        lines.append("Segnale di Gagarin oggi: nessuno (trend c'è, ma manca la rottura o la ripresa)")
    else:
        lines.append("Segnale di Gagarin oggi: nessuno. Con mercato laterale le regole dicono di stare fuori.")
    if t and atr:
        direction = "LONG" if t > 0 else "SHORT"
        stop, target = strategy.levels(direction, price, atr)
        lines.append(f"Se apri {direction} ora: 🛑 stop {f(stop, d)} · 🎯 take profit {f(target, d)}")
        fx = 1.0 if currency == "EUR" else eurusd
        if account and fx:
            risk_eur = account * risk_pct / 100
            units = risk_eur / (abs(price - stop) / fx)
            notional = units * price / fx
            lines.append(f"🔢 Quantità {f(units, 4)} · ❌ rischi {f(risk_eur, 2)} € · "
                         f"✅ puoi guadagnare {f(risk_eur * strategy.TARGET_ATR / strategy.STOP_ATR, 2)} € "
                         f"(margine circa {f(notional / LEVERAGE.get(_key_of(symbol), 5), 2)} €)")
    lines.append(STATUS_LINE[status])
    lines.append("Analisi automatica, non una previsione: il mercato può fare il contrario.")
    return "\n".join(lines)


def _rank_row(key: str, now: datetime, fetcher: Callable[..., Bars]) -> tuple[tuple, str]:
    symbol, label, d, _cur, _status = CATALOG[key]
    try:
        daily = fetcher(symbol, range_="2y", interval="1d")
    except DataError:
        return (9, 0), f"❔ {label} — dati non disponibili"
    bars = completed_daily(daily, now)
    price = daily.last_price
    if len(bars) < strategy.MIN_BARS or not price:
        return (9, 0), f"❔ {label} — storico troppo corto"
    t = strategy.trend(bars)
    atr = strategy.ind.atr(bars.high, bars.low, bars.close)
    setup = strategy.evaluate(bars)
    if setup:
        icon = "🟢" if setup.direction == "LONG" else "🔴"
        return (0, 0), f"{icon} {label} — SEGNALE {setup.direction} oggi (scrivi «analizza {key}»)"
    if not t or not atr:
        return (8, 0), f"⚪ {label} — laterale: niente da fare"
    level = max(bars.high[-20:]) if t > 0 else min(bars.low[-20:])
    gap = max(0.0, (level - price) / atr if t > 0 else (price - level) / atr)
    icon, word = ("🟢", "rialzo") if t > 0 else ("🔴", "ribasso")
    where = "sopra" if t > 0 else "sotto"
    if gap == 0:
        return (1, 0), f"{icon} {label} — {word}, già {where} {f(level, d)}: la rottura va confermata dalla chiusura"
    return (2, gap), (f"{icon} {label} — {word}, manca {f(gap, 1)} ATR alla rottura "
                      f"({f(level, d)})")


def ranking(now: datetime | None = None, fetcher: Callable[..., Bars] = fetch) -> str:
    """Classifica degli strumenti per vicinanza a un segnale di Gagarin (non per probabilità)."""
    now = now or datetime.now(timezone.utc)
    rows = sorted((_rank_row(k, now, fetcher) for k in RANKED), key=lambda r: r[0])
    rome = now.astimezone(ZoneInfo("Europe/Rome"))
    active = [text for (group, _), text in rows if group < 8]
    flat = [text for (group, _), text in rows if group >= 8]
    lines = [f"🏆 CLASSIFICA GAGARIN — {rome:%H:%M}", ""]
    lines += [f"{i}. {text}" for i, text in enumerate(active, 1)]
    lines += flat
    lines += ["", "Ordine: prima i segnali di oggi, poi i trend più vicini alla rottura dei massimi/minimi a 20 giorni.",
              "1 ATR = il movimento medio di una giornata. Non è una previsione."]
    return "\n".join(lines)


def answer(text: str, **kw) -> str | None:
    """Risposta a un messaggio Telegram, oppure None se non è un comando di analisi."""
    if not is_command(text):
        return None
    if _first_word(text) in RANKING_WORDS:
        return ranking(now=kw.get("now"), fetcher=kw.get("fetcher", fetch))
    rest = text.strip().split(None, 1)
    if len(rest) < 2:
        return help_text()
    return analyze(rest[1], **kw)


__all__ = ["answer", "analyze", "ranking", "is_command", "resolve", "help_text"]
