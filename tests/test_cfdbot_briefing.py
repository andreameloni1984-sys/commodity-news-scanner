import re
from datetime import datetime, timedelta, timezone

from cfdbot import briefing, strategy
from cfdbot.data import Bars

from .cfd_helpers import bars_from

# Martedì 24/11/2026 08:40 ora di Roma
NOW = datetime(2026, 11, 24, 7, 40, tzinfo=timezone.utc)
CPI = {"title": "CPI m/m", "country": "USD", "date": "2026-11-24T08:30:00-05:00", "impact": "High",
       "forecast": "0.3%", "previous": "0.2%"}
OIL = {"title": "Crude Oil Inventories", "country": "USD", "date": "2026-11-24T10:30:00-05:00", "impact": "Medium",
       "forecast": "-1.2M", "previous": "2.1M"}
NOISE = [{"title": "Low thing", "country": "USD", "date": "2026-11-24T09:00:00-05:00", "impact": "Low"},
         {"title": "RBNZ Official Cash Rate", "country": "NZD", "date": "2026-11-24T09:00:00-05:00", "impact": "High"}]


def fetcher(symbol, range_="2y", interval="1d"):
    return bars_from([100 * 1.002 ** i for i in range(300)])


CTX = {"trump": [{"title": "Trump announces tariffs", "bias": [{"instrument": "GOLD", "bias": "LONG_BIAS"}]}]}


def test_morning_brief_once_with_events_and_trump():
    sent = []
    st = briefing.run(NOW, fetcher=fetcher, calendar_fetcher=lambda: [CPI, OIL] + NOISE,
                      context_fetcher=lambda: CTX, send=lambda t: sent.append(t) or True, st={})
    brief = next(t for t in sent if "BOLLETTINO" in t)
    assert "martedì 24/11" in brief
    assert "14:30 CPI m/m" in brief and "16:30 Crude Oil Inventories" in brief
    assert "Low thing" not in brief and "RBNZ" not in brief
    assert "• Trump announces tariffs\n   → Oro ⬆️" in brief
    assert "Zone pericolose: 14:15–14:45, 16:15–16:45" in brief
    sent.clear()
    briefing.run(NOW + timedelta(minutes=15), fetcher=fetcher, calendar_fetcher=lambda: [CPI],
                 context_fetcher=lambda: CTX, send=lambda t: sent.append(t) or True, st=st)
    assert not any("BOLLETTINO" in t for t in sent)


def test_danger_alert_once_before_event():
    st = {"brief_date": "2026-11-24"}
    sent = []
    before = datetime(2026, 11, 24, 13, 0, tzinfo=timezone.utc)  # 14:00 a Roma, CPI alle 14:30
    briefing.run(before, fetcher=fetcher, calendar_fetcher=lambda: [CPI, OIL], send=lambda t: sent.append(t) or True, st=st)
    assert len(sent) == 1 and "ZONA PERICOLOSA" in sent[0] and "tra 30 minuti" in sent[0]
    assert "Oro" in sent[0] and "14:15 alle 14:45" in sent[0]
    briefing.run(before + timedelta(minutes=15), fetcher=fetcher, calendar_fetcher=lambda: [CPI, OIL],
                 send=lambda t: sent.append(t) or True, st=st)
    assert len(sent) == 1


def test_oil_data_affects_only_oil_and_weekend_is_quiet():
    assert briefing.affected("Crude Oil Inventories") == ("wti",)
    sent = []
    saturday = datetime(2026, 11, 28, 8, 0, tzinfo=timezone.utc)
    briefing.run(saturday, fetcher=fetcher, calendar_fetcher=lambda: [CPI], send=lambda t: sent.append(t) or True, st={})
    assert sent == []


def test_trump_lines_skip_empty_posts_tag_topics_and_cut_on_sentence():
    now = datetime(2026, 11, 23, 7, 30, tzinfo=timezone.utc)
    ctx = {"trump": [
        {"title": "Quote post from November 23, 2026", "published": "2026-11-23T05:08:30+00:00", "bias": []},
        {"title": "It is incredible what happened in Minnesota, they own it and almost all are on some form of "
                  "welfare and nobody does anything about it, which is a disgrace for the once great State. MAKE AMERIC",
         "published": "2026-11-22T21:53:08+00:00", "bias": []},
        {"title": "Isn’t it interesting that Oil prices have dropped precipitously after the Midterm Elections? "
                  "I said that was going to happen.", "published": "2026-11-22T21:49:11+00:00", "bias": []},
        {"title": "Tariffs on gold imports", "published": "2026-11-22T20:00:00+00:00",
         "bias": [{"instrument": "GOLD", "bias": "LONG_BIAS"}]},
        {"title": "Old post about oil", "published": "2026-11-20T20:00:00+00:00", "bias": []},
    ]}
    lines = briefing.trump_lines(ctx, now)
    text = "\n".join(lines)
    assert "Quote post" not in text and "Old post" not in text
    assert lines[0].startswith("• Isn’t it interesting that Oil") and "→ Petrolio WTI" in lines[0]
    assert "→ Oro ⬆️" in lines[1]
    assert "MAKE AMERIC" not in text and lines[2].endswith("great State.")


def test_short_text_cuts_on_word_when_no_sentence_end():
    out = briefing.short_text("word " * 80)
    assert out.endswith("…") and len(out) <= briefing.MAX_TRUMP_CHARS + 1


PMI = {"title": "Flash Manufacturing PMI", "country": "USD", "date": "2026-11-24T09:45:00-05:00",
       "impact": "Medium", "forecast": "54.5", "previous": "56.0"}
SPEECH = {"title": "FOMC Member Williams Speaks", "country": "USD", "date": "2026-11-24T16:00:00-05:00",
          "impact": "Medium"}


def test_medium_events_in_brief_and_light_alert_30_minutes_before():
    sent = []
    st = briefing.run(NOW, fetcher=fetcher, calendar_fetcher=lambda: [CPI, PMI, SPEECH],
                      context_fetcher=lambda: CTX, send=lambda t: sent.append(t) or True, st={})
    brief = next(t for t in sent if "BOLLETTINO" in t)
    assert "🟡 15:45 Flash Manufacturing PMI [importanza media]" in brief and "Williams" not in brief
    assert "Zone pericolose: 14:15–14:45." in brief and "🟡 Dati di importanza media" in brief
    assert "ti avviso 30 minuti prima" in brief
    sent.clear()
    at = datetime(2026, 11, 24, 14, 15, tzinfo=timezone.utc)      # 15:15 a Roma, 30 minuti prima
    briefing.run(at, fetcher=fetcher, calendar_fetcher=lambda: [CPI, PMI], context_fetcher=lambda: CTX,
                 send=lambda t: sent.append(t) or True, st=st)
    assert len(sent) == 1 and sent[0].startswith("🟡 ATTENZIONE — tra 30 minuti (15:45): Flash Manufacturing PMI (previsto 54.5")
    assert "dalle 15:40 alle 15:50" in sent[0]
    sent.clear()
    briefing.run(at + timedelta(minutes=5), fetcher=fetcher, calendar_fetcher=lambda: [CPI, PMI],
                 context_fetcher=lambda: CTX, send=lambda t: sent.append(t) or True, st=st)
    assert sent == []


def test_medium_alert_not_sent_too_early():
    sent = []
    early = datetime(2026, 11, 24, 14, 0, tzinfo=timezone.utc)     # 45 minuti prima
    briefing.run(early, fetcher=fetcher, calendar_fetcher=lambda: [PMI], context_fetcher=lambda: CTX,
                 send=lambda t: sent.append(t) or True, st={"brief_date": "2026-11-24"})
    assert sent == []


ECB = {"title": "ECB Main Refinancing Rate", "country": "EUR", "date": "2026-11-24T15:00:00+01:00",
       "impact": "High", "forecast": "2.00%", "previous": "2.00%"}
TANKAN = {"title": "Tankan Manufacturing Index", "country": "JPY", "date": "2026-11-24T10:50:00+09:00",
          "impact": "Medium", "forecast": "12", "previous": "11"}
LAGARDE = {"title": "ECB President Lagarde Speaks", "country": "EUR", "date": "2026-11-24T16:00:00+01:00",
           "impact": "Medium"}


def test_other_major_currencies_are_listed_tagged_and_alerted():
    sent = []
    briefing.run(NOW, fetcher=fetcher, calendar_fetcher=lambda: [ECB, TANKAN, LAGARDE] + NOISE,
                 context_fetcher=lambda: CTX, send=lambda t: sent.append(t) or True, st={})
    brief = next(t for t in sent if "BOLLETTINO" in t)
    assert "📅 Dati macro importanti oggi" in brief
    assert "🔴 15:00 [EUR] ECB Main Refinancing Rate" in brief
    assert "🟡 02:50 [JPY] Tankan Manufacturing Index [importanza media]" in brief
    assert "Lagarde" not in brief and "RBNZ" not in brief
    sent.clear()
    at = datetime(2026, 11, 24, 13, 30, tzinfo=timezone.utc)      # 14:30 a Roma, BCE alle 15:00
    briefing.run(at, fetcher=fetcher, calendar_fetcher=lambda: [ECB], send=lambda t: sent.append(t) or True,
                 st={"brief_date": "2026-11-24"})
    assert len(sent) == 1 and "ZONA PERICOLOSA — tra 30 minuti (15:00): [EUR] ECB Main Refinancing Rate" in sent[0]
    assert "Oro" in sent[0] and "14:45 alle 15:15" in sent[0]


def test_open_position_on_the_affected_market_says_when_to_close():
    sent = []
    open_pos = {"oro": {"direction": "LONG", "stop": 2300.0, "target": 2400.5}}
    briefing.run(datetime(2026, 11, 24, 13, 0, tzinfo=timezone.utc), fetcher=fetcher, calendar_fetcher=lambda: [CPI],
                 send=lambda t: sent.append(t) or True, st={"brief_date": "2026-11-24"}, cfd_state={"open": open_pos})
    assert len(sent) == 1 and "ZONA PERICOLOSA" in sent[0]
    assert ("📂 Posizione aperta dal bot su Oro LONG: stop 2300,00, obiettivo 2400,50. "
            "Chiudila o proteggila entro 14:15.") in sent[0]


def intraday(t, last):
    """Barre a 5 minuti: nei 15 minuti dopo t massimo 80,5 e minimo 79,5; poi il prezzo arriva a last."""
    times = [t - timedelta(minutes=30) + timedelta(minutes=5 * i) for i in range(19)]   # fino a t+60
    highs, lows, closes = [], [], []
    for ts in times:
        if ts < t:
            hi, lo = 80.0, 79.0
        elif ts < t + timedelta(minutes=15):
            hi, lo = 80.5, 79.5
        else:
            hi, lo = last + 0.1, last - 0.1
        highs.append(hi)
        lows.append(lo)
        closes.append((hi + lo) / 2)
    closes[-1] = last
    return Bars("CL=F", times, closes, highs, lows, closes, last_price=last, last_price_time=times[-1])


def market(t, last):
    def fetch_market(symbol, range_="2y", interval="1d"):
        return intraday(t, last) if interval == "5m" else fetcher(symbol)
    return fetch_market


OIL_T = datetime(2026, 11, 24, 15, 30, tzinfo=timezone.utc)      # Crude Oil Inventories, 16:30 a Roma


def test_breakout_after_the_window_opens_long_with_stop_and_target_once(monkeypatch):
    monkeypatch.setattr(briefing, "INVIA_APERTURE", True)
    sent = []
    kwargs = dict(calendar_fetcher=lambda: [OIL], send=lambda t: sent.append(t) or True,
                  st={"brief_date": "2026-11-24"})
    briefing.run(OIL_T + timedelta(minutes=60), fetcher=market(OIL_T, 80.9), **kwargs)
    entries = [m for m in sent if m.startswith("🟢 APERTURA")]
    assert len(entries) == 1 and "APERTURA LONG — Petrolio WTI a 80,90" in entries[0]
    stop = float(re.search(r"Stop loss ([\d,]+)", entries[0]).group(1).replace(",", "."))
    target = float(re.search(r"take profit ([\d,]+)", entries[0]).group(1).replace(",", "."))
    assert stop < 80.9 < target
    assert "🔬 IN OSSERVAZIONE" in entries[0] and "non un ordine" in entries[0]
    assert len(kwargs["st"]["aperture"]) == 1 and kwargs["st"]["aperture"][0]["status"] == "aperta"
    sent.clear()
    briefing.run(OIL_T + timedelta(minutes=70), fetcher=market(OIL_T, 81.2), **kwargs)
    assert not any("APERTURA" in m for m in sent)


def test_error_in_the_entry_rule_does_not_stop_the_morning_brief(monkeypatch):
    sent = []

    def broken(*args, **kwargs):
        raise ValueError("dati non validi")

    monkeypatch.setattr(briefing, "entry_lines", broken)
    briefing.run(OIL_T + timedelta(minutes=60), fetcher=market(OIL_T, 80.9), calendar_fetcher=lambda: [OIL],
                 context_fetcher=lambda: None, send=lambda t: sent.append(t) or True, st={})
    assert any("BOLLETTINO" in t for t in sent)


def test_invalidation_is_half_an_atr_beyond_the_broken_level_long_and_short(monkeypatch):
    monkeypatch.setattr(briefing, "INVIA_APERTURE", True)
    for price, direction, level in ((80.9, "LONG", 80.5), (79.1, "SHORT", 79.5)):
        sent = []
        kwargs = dict(calendar_fetcher=lambda: [OIL], send=lambda t: sent.append(t) or True,
                      st={"brief_date": "2026-11-24"})
        briefing.run(OIL_T + timedelta(minutes=60), fetcher=market(OIL_T, price), **kwargs)
        entries = [m for m in sent if m.startswith("🟢 APERTURA")]
        assert len(entries) == 1 and f"APERTURA {direction}" in entries[0]
        stop = float(re.search(r"Stop loss ([\d,]+)", entries[0]).group(1).replace(",", "."))
        inv = float(re.search(r"non vale più se il prezzo torna (?:sotto|sopra) ([\d,]+)",
                              entries[0]).group(1).replace(",", "."))
        atr = abs(price - stop) / strategy.STOP_ATR
        sign = 1 if direction == "LONG" else -1
        assert abs(inv - (level - sign * briefing.INVALIDA_ATR * atr)) < 0.05, (direction, inv)
        assert f"0,5 ATR oltre il livello {level:.2f}".replace(".", ",") in entries[0]


def test_breakout_is_recorded_but_not_sent_while_the_rule_is_unmeasured():
    sent = []
    kwargs = dict(calendar_fetcher=lambda: [OIL], send=lambda t: sent.append(t) or True,
                  st={"brief_date": "2026-11-24"})
    briefing.run(OIL_T + timedelta(minutes=60), fetcher=market(OIL_T, 80.9), **kwargs)
    assert not any("APERTURA" in m for m in sent)
    assert len(kwargs["st"]["aperture"]) == 1 and kwargs["st"]["aperture"][0]["status"] == "aperta"


def test_no_breakout_inside_the_range_or_with_a_position_already_open():
    sent = []
    kwargs = dict(calendar_fetcher=lambda: [OIL], send=lambda t: sent.append(t) or True,
                  st={"brief_date": "2026-11-24"})
    briefing.run(OIL_T + timedelta(minutes=60), fetcher=market(OIL_T, 80.2), **kwargs)
    assert not any("APERTURA" in m for m in sent)
    briefing.run(OIL_T + timedelta(minutes=60), fetcher=market(OIL_T, 80.9),
                 cfd_state={"open": {"wti": {"direction": "SHORT", "stop": 81.0, "target": 79.0}}}, **kwargs)
    assert not any("APERTURA" in m for m in sent)


def review_bars(start, rows):
    """Barre a 5 minuti da start; rows = [(massimo, minimo, chiusura)]."""
    times = [start + timedelta(minutes=5 * i) for i in range(len(rows))]
    highs, lows, closes = [r[0] for r in rows], [r[1] for r in rows], [r[2] for r in rows]
    return Bars("CL=F", times, closes, highs, lows, closes, last_price=closes[-1], last_price_time=times[-1])


def open_record():
    return {"status": "aperta", "instrument": "wti", "direction": "LONG", "entry": 80.9, "stop": 78.0,
            "target": 84.0, "spread": 0.03, "risk": 2.9, "opened_at": OIL_T.isoformat()}


def test_aperture_closes_on_target_with_spread_cost():
    rec = open_record()
    bars = review_bars(OIL_T + timedelta(minutes=5), [(81.0, 80.5, 80.8), (84.5, 81.0, 84.2)])
    briefing.review_apertures([rec], OIL_T + timedelta(minutes=10), lambda *a, **k: bars)
    assert rec["status"] == "chiusa" and rec["result"] == "obiettivo"
    assert rec["R_net"] == round(((84.0 - 80.9) - 0.03) / 2.9, 3)


def test_aperture_stop_wins_when_stop_and_target_touch_in_the_same_bar():
    rec = open_record()
    bars = review_bars(OIL_T + timedelta(minutes=5), [(84.5, 77.5, 80.0)])
    briefing.review_apertures([rec], OIL_T + timedelta(minutes=10), lambda *a, **k: bars)
    assert rec["result"] == "stop" and rec["R_net"] < 0


def test_aperture_stays_open_then_closes_after_seven_days_at_last_price():
    rec = open_record()
    bars = review_bars(OIL_T + timedelta(minutes=5), [(81.0, 80.5, 80.8), (81.2, 80.6, 80.9)])
    briefing.review_apertures([rec], OIL_T + timedelta(days=1), lambda *a, **k: bars)
    assert rec["status"] == "aperta"
    briefing.review_apertures([rec], OIL_T + timedelta(days=8), lambda *a, **k: bars)
    assert rec["status"] == "chiusa" and rec["result"] == "tempo" and rec["exit"] == 80.9


def test_aperture_summary_line_counts_closed_trades():
    recs = [{"status": "chiusa", "R_net": 1.0}, {"status": "chiusa", "R_net": -1.0}, {"status": "aperta"}]
    assert briefing.aperture_lines(recs) == [
        "🔬 Aperture in osservazione: 3 segnalate, 2 chiuse (vittorie 1/2, R netto medio +0,00)"]
    assert briefing.aperture_lines([]) == []


def test_macro_lines_dollar_yields_and_opec():
    def f(symbol, **_):
        closes = [100.0] * 20 + [102.0] if symbol == "DX-Y.NYB" else [4.5] * 20 + [4.8]
        return bars_from(closes)
    opec = {"title": "OPEC-JMMC Meetings", "country": "ALL", "date": "2026-11-26T08:00:00-05:00", "impact": "Medium"}
    lines = briefing.macro_lines(f, [opec], NOW)
    assert lines[0].startswith("• Dollaro (indice DXY): 102,0, +2,0% in una settimana → pressione sull'oro")
    assert "+30 punti base in una settimana → pressione su oro e Nasdaq" in lines[1]
    assert lines[2].startswith("• 🛢️ OPEC-JMMC Meetings: gio 26/11 14:00")
