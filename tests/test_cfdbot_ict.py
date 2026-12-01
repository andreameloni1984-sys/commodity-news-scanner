from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from cfdbot import ict, messages, report_card, state

NY = ZoneInfo("America/New_York")


def b(h, m, o, hi, lo, c):
    return [time(h, m), o, hi, lo, c]


PREV = [b(9, 30, 100, 101, 99, 100), b(10, 0, 100, 100.5, 99.5, 100)]   # ieri: minimo 99, massimo 101
TODAY = [
    b(3, 0, 100, 100.4, 99.8, 100.0), b(3, 15, 100, 100.3, 99.6, 99.7), b(3, 30, 99.7, 100.2, 99.5, 99.6),
    b(3, 45, 99.6, 99.7, 98.6, 98.8),            # presa del minimo di ieri (99)
    b(4, 0, 98.8, 99.4, 98.7, 99.3),
    b(4, 15, 99.3, 100.6, 99.3, 100.5),          # chiude sopra 100.4 (massimo delle 3 candele prima): cambio di struttura
    b(4, 30, 100.5, 101.0, 99.6, 100.9),         # minimo 99.6 > massimo di 2 candele prima (99.4): fair value gap
]


def test_find_long_setup():
    s = ict.find_setup(PREV, TODAY, 1)
    assert s and s["side"] == 1 and s["level"] == 99 and s["fvg"] == (99.4, 99.6) and s["entry"] == 99.6
    assert s["extreme"] == 98.6
    assert ict.find_setup(PREV, TODAY, -1) is None


def test_evaluate_fill_then_target():
    alert = {"side": 1, "entry": 99.6, "stop": 98.5, "target1": 101.8, "ready_at": "04:30"}
    later = TODAY + [b(4, 45, 100.9, 101.0, 99.55, 99.8), b(5, 0, 99.8, 102.0, 99.7, 101.9)]
    assert ict.evaluate(alert, later) == {"result": "obiettivo 2R", "r": 2.0}
    assert ict.evaluate(alert, TODAY + [b(4, 45, 100.9, 101.0, 100.0, 100.5)]) is None


def test_message_and_report():
    a = {"key": "nasdaq", "day": "2026-12-01", "side": 1, "entry": 99.6, "stop": 98.5, "target1": 101.8,
         "target2": 104.0, "level": 99.0, "fvg": [99.4, 99.6], "sweep_at": "03:45", "mss_at": "04:15",
         "stop_dist": 1.1, "target_dist": 2.2, "smt": "✅ Divergenza SMT: Nasdaq ha fatto il nuovo minimo, S&P 500 no",
         "risk_pct": 2, "risk_eur": 2.0, "units": 1.8, "notional_eur": 160.0}
    text = messages.ict_signal("Nasdaq 100", "US 100", 1, a)
    assert "🔍 MODELLO ICT — Nasdaq 100 · 🟢 LONG" in text and "alle 09:45" in text and "Divergenza SMT" in text
    assert "Ingresso: quando il prezzo torna a 99,6" in text and "IN OSSERVAZIONE" in text
    st = state.empty()
    st["ict"]["closed"] = [{**a, "result": "stop", "r": -1.0, "closed_at": "2026-12-01T21:00:00+00:00"}]
    assert "🔍 Modello ICT" in report_card.build(st, datetime(2026, 12, 2, tzinfo=timezone.utc))


def test_process_sends_once_and_tracks(monkeypatch):
    day = datetime(2026, 12, 1).date()
    prev_day = day - timedelta(days=1)

    class Bars:
        def __init__(self, rows):
            self.time = [datetime.combine(d, t, NY).astimezone(timezone.utc) for d, t, *_ in rows]
            self.open = [r[2] for r in rows]; self.high = [r[3] for r in rows]
            self.low = [r[4] for r in rows]; self.close = [r[5] for r in rows]
    # l'ultima candela nei dati è considerata ancora in formazione: ne serve una dopo il gap
    rows = ([(prev_day, x[0], *x[1:]) for x in PREV] + [(day, x[0], *x[1:]) for x in TODAY]
            + [(day, time(4, 45), 100.9, 101.0, 100.6, 100.8)])
    fetch = lambda sym, range_="5d", interval="5m": Bars(rows)
    st, out = state.empty(), []
    now = datetime.combine(day, time(5, 5), NY)
    ict.process(now, fetch, st, lambda e, s: {"risk_pct": 2, "risk_eur": 2.0, "units": 1.0}, out.append,
                calendar_fetcher=lambda: [])
    assert len([m for m in out if "MODELLO ICT" in m]) == 4          # stesso setup sui 4 strumenti di prova
    out.clear()
    ict.process(now + timedelta(minutes=15), fetch, st, lambda e, s: {}, out.append, calendar_fetcher=lambda: [])
    assert not out


def test_updates_fill_expired_and_escaped():
    base = {"side": 1, "entry": 99.6, "stop": 98.5, "target1": 101.8, "ready_at": "04:30"}
    a = dict(base)
    assert ict.evaluate(a, TODAY + [b(4, 45, 100.9, 101.0, 99.55, 99.8)]) is None and a["fill_at"] == "04:45:00"
    a = dict(base)
    assert ict.evaluate(a, TODAY + [b(4, 45, 100.9, 102.0, 100.5, 101.9)])["result"] == "scappato senza ritorno"
    a = dict(base)
    assert ict.evaluate(a, TODAY + [b(12, 15, 100.9, 101.0, 100.5, 100.8)])["result"] == "non entrato"
    msg = messages.ict_update("Oro", 2, {**base, "day": "2026-12-01", "fill_at": "10:00:00", "last_price": 99.9}, "fill")
    assert "ingresso SCATTATO alle 16:00" in msg and "NON entrare adesso" in msg
    assert "Cancella l'ordine" in messages.ict_update("Oro", 2, base, "expired")
    assert "il treno è passato" in messages.ict_update("Oro", 2, base, "escaped")


def test_gold_alert_gives_distances_from_current_price():
    a = {"key": "oro", "day": "2026-11-30", "side": 1, "entry": 3666.4, "stop": 3634.2, "target1": 3730.8,
         "target2": 3781.6, "level": 3642.7, "fvg": [3650.4, 3666.4], "sweep_at": "09:00", "mss_at": "09:45",
         "stop_dist": 32.2, "target_dist": 64.4, "smt": "", "now_price": 3669.4, "basis_risk": True}
    text = messages.ict_signal("Oro", "Gold", 2, a)
    assert "USA LE DISTANZE" in text and "Ingresso: 3,00 $ sotto il prezzo attuale" in text
    assert "Stop: 35,20 $ sotto" in text and "Obiettivo 1: 61,40 $ sopra" in text
    assert text.index("USA LE DISTANZE") > text.index("Obiettivo 2")
    upd = messages.ict_update("Oro", 2, {**a, "fill_at": "10:15:00", "last_price": 3666.5}, "fill")
    assert "stop 32,20 $ e obiettivo 64,40 $ dal tuo prezzo d'ingresso" in upd
    nq = messages.ict_signal("Nasdaq 100", "US 100", 1, {**a, "key": "nasdaq", "basis_risk": False})
    assert "USA LE DISTANZE" not in nq



def test_last_bar_in_data_is_not_used_yet():
    day = datetime(2026, 12, 1).date()
    prev_day = day - timedelta(days=1)

    class Bars:
        def __init__(self, rows):
            self.time = [datetime.combine(d, t, NY).astimezone(timezone.utc) for d, t, *_ in rows]
            self.open = [r[2] for r in rows]; self.high = [r[3] for r in rows]
            self.low = [r[4] for r in rows]; self.close = [r[5] for r in rows]
    rows = [(prev_day, x[0], *x[1:]) for x in PREV] + [(day, x[0], *x[1:]) for x in TODAY]   # gap = ultima candela
    st, out = state.empty(), []
    ict.process(datetime.combine(day, time(5, 5), NY), lambda *a, **k: Bars(rows), st, lambda e, s: {}, out.append,
                calendar_fetcher=lambda: [])
    assert not out


def test_news_and_trend_notes():
    day = datetime(2026, 11, 30).date()
    cal = [{"title": "Chicago PMI", "country": "USD", "impact": "Low", "date": "2026-11-30T09:45:00-05:00"}]
    note = ict.news_note(day, "09:45", cal)
    assert "Chicago PMI" in note and "15:45" in note and "notizia" in note
    assert ict.news_note(day, "11:00", cal) == ""
    assert ict.trend_note(1, None, datetime(2026, 11, 30, tzinfo=timezone.utc)) == (None, "")
    a = {"key": "oro", "day": "2026-11-30", "side": 1, "entry": 1.0, "stop": 0.5, "target1": 2.0, "target2": 3.0,
         "level": 0.9, "fvg": [0.8, 1.0], "sweep_at": "09:00", "mss_at": "09:45", "stop_dist": 0.5, "target_dist": 1.0,
         "smt": "", "trend_note": "⚠️ Contro il trend giornaliero: il video consiglia di seguire il quadro più grande",
         "news": note}
    text = messages.ict_signal("Oro", "Gold", 2, a)
    assert "Contro il trend giornaliero" in text and "Chicago PMI" in text


def test_smt_wording_and_wrong_index_warning():
    day = datetime(2026, 12, 1).date()
    prev = day - timedelta(days=1)
    hi = [b(10, 0, 100, 101, 99, 100)]
    took = [b(10, 0, 100, 102, 99, 101)]       # sopra il massimo di ieri (101)
    held = [b(10, 0, 100, 100.8, 99, 100)]
    days = {"sp500": {prev: hi, day: took}, "nasdaq": {prev: hi, day: took}, "dow": {prev: hi, day: held}}
    note = ict.smt_note("nasdaq", -1, day, days)
    assert note.startswith("⚠️ Divergenza SMT: S&P 500 e Nasdaq hanno fatto il nuovo massimo, Dow no")
    assert "il video consiglia di operare Dow" in note
    days2 = {"sp500": {prev: hi, day: held}, "nasdaq": {prev: hi, day: took}, "dow": {prev: hi, day: held}}
    assert ict.smt_note("sp500", -1, day, days2).startswith("✅ Divergenza SMT: Nasdaq ha fatto")


def test_news_note_shows_at_most_three_most_important():
    day = datetime(2026, 12, 1).date()
    cal = [{"title": t, "country": "USD", "impact": imp, "date": f"2026-12-01T10:0{i}:00-05:00"}
           for i, (t, imp) in enumerate([("Omdia Vehicle Sales", "Low"), ("ISM Manufacturing PMI", "Medium"),
                                          ("JOLTS", "Medium"), ("Construction Spending", "Low"), ("RCM/TIPP", "Low")])]
    note = ict.news_note(day, "10:00", cal)
    assert "ISM Manufacturing PMI" in note and "JOLTS" in note and "e altri 2 dati" in note
    assert "Omdia" not in note or note.count("«") == 3


def test_structure_shift_must_come_within_two_hours():
    late = [b(3, 0, 100, 100.4, 99.8, 100.0), b(3, 15, 100, 100.3, 99.6, 99.7), b(3, 30, 99.7, 100.2, 99.5, 99.6),
            b(3, 45, 99.6, 99.7, 98.6, 98.8)] + [b(4 + k // 4, (k % 4) * 15, 99, 99.4, 98.9, 99.2) for k in range(9)] \
           + [b(6, 15, 99.3, 100.6, 99.3, 100.5), b(6, 30, 100.5, 101.0, 99.6, 100.9)]
    assert ict.find_setup(PREV, late, 1) is None
    assert ict.find_setup(PREV, TODAY, 1) is not None
