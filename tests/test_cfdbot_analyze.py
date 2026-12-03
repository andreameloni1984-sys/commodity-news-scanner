from datetime import datetime, timedelta, timezone

from cfdbot import analyze, listen
from cfdbot.data import DataError
from tests.cfd_helpers import bars_from, uptrend_then_breakout

NOW = datetime(2026, 12, 3, 15, tzinfo=timezone.utc)


def fetcher_for(closes):
    start = NOW - timedelta(days=len(closes) - 1)
    def fetch(symbol, **_):
        return bars_from(closes, symbol=symbol, start=start)
    return fetch


def test_commands_and_aliases():
    assert analyze.is_command("analizza oro") and analyze.is_command("/analizza@GagarinBot gold")
    assert not analyze.is_command("ciao") and not analyze.is_command("")
    assert analyze.resolve("Gold")[1] == "Oro" and analyze.resolve("s&p")[1] == "S&P 500"
    assert analyze.resolve("nvda")[0] == "NVDA" and analyze.resolve("enel.mi")[3] == "EUR"
    assert analyze.resolve("che ne pensi?") is None
    assert "analizza oro" in analyze.answer("analizza")
    assert analyze.answer("buongiorno") is None


def test_uptrend_breakout_gives_long_levels_and_size():
    closes = uptrend_then_breakout()
    text = analyze.analyze("oro", now=NOW + timedelta(days=1), fetcher=fetcher_for(closes),
                           account=200, risk_pct=2, eurusd=1.0)
    assert "ORO" in text and "⬆️ rialzo" in text
    assert "Segnale secondo le regole di Gagarin" in text and "LONG" in text
    assert "Se apri LONG ora: 🛑 stop" in text and "rischi 4,00 €" in text
    assert "testate su 10 anni" in text


def test_flat_market_and_untested_warning():
    closes = [100 + (i % 2) for i in range(260)]
    text = analyze.analyze("rame", now=NOW, fetcher=fetcher_for(closes), account=200, eurusd=1.0)
    assert "laterale" in text and "stare fuori" in text and "Se apri" not in text
    assert "NON funzionavano" in text


def test_missing_data():
    def boom(symbol, **_):
        raise DataError("x")
    assert "dati non disponibili" in analyze.analyze("NVDA", fetcher=boom)


def test_listener_replies_only_to_own_chat_and_recent_messages():
    now = datetime.now(timezone.utc)
    ts = lambda m: int((now - timedelta(minutes=m)).timestamp())  # noqa: E731
    updates = [
        {"update_id": 1, "message": {"chat": {"id": 42}, "date": ts(1), "text": "analizza"}},
        {"update_id": 2, "message": {"chat": {"id": 99}, "date": ts(1), "text": "analizza"}},   # altra chat
        {"update_id": 3, "message": {"chat": {"id": 42}, "date": ts(90), "text": "analizza"}},  # vecchio
        {"update_id": 4, "message": {"chat": {"id": 42}, "date": ts(1), "text": "ciao"}},       # non comando
    ]
    sent = []
    assert listen.handle_updates(updates, "42", now, sent.append) == 1
    assert len(sent) == 1 and "analizza oro" in sent[0]


def test_ranking_orders_signals_then_nearest_trend_then_flat():
    up = uptrend_then_breakout()                       # segnale LONG
    trend_only = [100 * 1.002 ** i for i in range(240)] + [100 * 1.002 ** 239 * (1 - 0.003 * i) for i in range(1, 21)]
    flat = [100 + (i % 2) for i in range(260)]
    series = {"GC=F": up, "CL=F": flat}

    def fetch(symbol, **_):
        closes = series.get(symbol, trend_only)
        if symbol == "^NDX":
            raise DataError("x")
        return bars_from(closes, symbol=symbol, start=NOW - timedelta(days=len(closes)))
    text = analyze.answer("/classifica", now=NOW, fetcher=fetch)
    lines = text.splitlines()
    assert lines[0].startswith("🏆 CLASSIFICA GAGARIN")
    assert lines[2].startswith("1. 🟢 Oro — SEGNALE LONG")
    assert "⚪ Petrolio WTI — laterale" in text and "❔ Nasdaq 100 — dati non disponibili" in text
    assert text.index("Petrolio WTI") > text.index("1. ")
    assert analyze.is_command("classifica") and "classifica" in analyze.help_text()
