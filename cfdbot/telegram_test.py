"""Invia un messaggio di prova su Telegram: python -m cfdbot.telegram_test

Usa i prezzi reali del momento per il riepilogo e un segnale d'esempio per mostrare il formato.
Non salva stato e non apre posizioni.
"""
from __future__ import annotations

import logging
import sys
from datetime import datetime, timezone

from . import messages, notify, strategy
from .data import DataError, fetch
from .instruments import BY_KEY, INSTRUMENTS
from .main import size_position, trend_row


def build(now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    rows = []
    for inst in INSTRUMENTS:
        try:
            rows.append(trend_row(inst, fetch(inst.yahoo, range_="2y", interval="1d"), now))
        except DataError:
            rows.append(f"{inst.name}: dati non disponibili")
    try:
        eurusd = fetch("EURUSD=X", range_="5d", interval="1d").last_price
    except DataError:
        eurusd = None
    gold = BY_KEY["oro"]
    # Il segnale oro SHORT di lunedì 23/11 ricalcolato con le regole attuali (ATR 101,15).
    entry, atr = 3572.60, 101.153
    stop, target = strategy.levels("SHORT", entry, atr)
    example = {"direction": "SHORT", "entry": entry, "stop": round(stop, 2), "target": round(target, 2),
               "stop_dist": round(stop - entry, 2), "target_dist": round(entry - target, 2),
               "target1": 3502.90, "target1_dist": round(entry - 3502.90, 2),
               "reasons": ["Trend ribassista (prezzo < SMA50 < SMA200)", "Chiusura sotto il minimo a 20 giorni"],
               **size_position(entry, stop, eurusd)}
    return "\n".join([
        "🧪 MESSAGGIO DI TEST — Gagarin CFD Bot",
        "Se leggi questo messaggio, il collegamento Telegram funziona.",
        "",
        "Trend attuali (prezzi reali):",
        *rows,
        "",
        "Il segnale oro SHORT di lunedì con il nuovo take profit a 2 ATR (ESEMPIO per reimpostare i livelli):",
        "",
        messages.new_signal(gold, example),
    ])


def examples() -> list[str]:
    """Esempi dei messaggi nuovi (ICT e cripto), con prezzi realistici: solo per vedere il formato."""
    from . import crypto
    try:
        eurusd = fetch("EURUSD=X", range_="5d", interval="1d").last_price
    except DataError:
        eurusd = 1.09
    head = "🧪 TEST — ESEMPIO DI FORMATO, NON OPERARE\n\n"
    ict_alert = {"key": "nasdaq", "day": "2026-12-01", "side": 1, "entry": 26512.0, "stop": 26398.0,
                 "target1": 26740.0, "target2": 26905.0, "level": 26420.5, "fvg": [26488.0, 26512.0],
                 "sweep_at": "04:15", "mss_at": "05:00", "stop_dist": 114.0, "target_dist": 228.0,
                 "smt": "✅ Divergenza SMT: Nasdaq ha fatto il nuovo minimo, S&P 500, Dow no "
                        "(il video consiglia di operare S&P 500, Dow)",
                 **size_position(26512.0, 26398.0, eurusd)}
    btc = crypto.COINS[0]
    long_ = {"direction": "LONG", "entry": 60400.0, "stop": 56900.0, "target": 65070.0, "stop_dist": 3500.0,
             "target_dist": 4670.0, "target1": 63200.0, "target1_dist": 2800.0, "after_crash": -0.31,
             "reasons": ["Trend rialzista (prezzo > SMA50 > SMA200)", "Chiusura sopra il massimo a 20 giorni"],
             **crypto.size(60400.0, 56900.0, eurusd, _account(), _risk()),
             "cfd": crypto.size_cfd(60400.0, 56900.0, eurusd, _account(), _risk())}
    short = {"direction": "SHORT", "entry": 60400.0, "stop": 63900.0, "target": 55730.0, "stop_dist": 3500.0,
             "target_dist": 4670.0, "reasons": ["Trend ribassista (prezzo < SMA50 < SMA200)", "Chiusura sotto il minimo a 20 giorni"],
             **crypto.size_cfd(60400.0, 63900.0, eurusd, _account(), _risk())}
    return [head + messages.ict_signal("Nasdaq 100", "US 100", 1, ict_alert),
            head + messages.crypto_signal(btc, long_),
            head + messages.crypto_signal(btc, short)]


def _account() -> float | None:
    from .main import _config
    return _config()[0]


def _risk() -> float:
    from .main import _config
    return _config()[1]


def main() -> int:
    logging.basicConfig(level=logging.INFO)
    texts = [build(), *examples()]
    for text in texts:
        print(text, "\n" + "=" * 60)
    if not notify.configured():
        print("::error::TELEGRAM_BOT_TOKEN o TELEGRAM_CHAT_ID mancanti nei secret del repository")
        return 1
    for text in texts:
        if not notify.send(text):
            print("::error::Telegram ha rifiutato il messaggio (token o chat id non validi?)")
            return 1
    print(f"{len(texts)} messaggi di test inviati.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
