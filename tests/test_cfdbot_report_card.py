from datetime import datetime, timedelta, timezone

from cfdbot import report_card, state

SAT = datetime(2026, 11, 28, 9, 30, tzinfo=timezone.utc)  # sabato 10:30 a Roma


def closed(key, r, verdict, days_ago=1):
    return {"key": key, "direction": "LONG", "exit_reason": "target" if r > 0 else "stop", "r": r,
            "closed_at": (SAT - timedelta(days=days_ago)).isoformat(), "sputnik": {"trump": verdict}}


def test_report_contents():
    st = state.empty()
    st["closed"] = [closed("oro", 2.0, "favore"), closed("wti", -1.0, "contro"), closed("oro", -1.0, "favore", 20)]
    text = report_card.build(st, SAT)
    assert "Ultimi 7 giorni: 2 chiusi" in text
    assert "Da quando è attivo: 3 chiusi" in text
    assert "Trump contro: 1 chiusi" in text
    assert "nessuno" in text


def test_due_once_per_week_on_saturday():
    st = state.empty()
    assert report_card.due(st, SAT)
    report_card.mark_sent(st, SAT)
    assert not report_card.due(st, SAT + timedelta(hours=2))
    assert not report_card.due(state.empty(), SAT - timedelta(days=1))
    assert report_card.due(st, SAT + timedelta(days=7))


def _con_tp(r_tp1, r, days_ago=1):
    return {**closed("oro", r, "favore", days_ago), "r_tp1": r_tp1}


def test_confronto_tp_aspetta_dieci_segnali():
    st = state.empty()
    st["closed"] = [_con_tp(0.5, -1.0)]
    text = report_card.build(st, SAT)
    assert "in attesa di almeno 10 segnali (ora 1)" in text
    assert "TP1: totale" not in text
    st["closed"] = [_con_tp(0.5, -1.0) for _ in range(report_card.MIN_CONFRONTO)]
    text = report_card.build(st, SAT)
    assert "TP1: totale +5.0R · TP2: totale -10.0R (10 segnali)" in text


def _ict(side, trend, r, news=False, silent=False):
    return {"result": "stop" if r < 0 else "target", "r": r, "side": side, "trend": trend,
            "news": news, "silent": silent, "closed_at": (SAT - timedelta(days=1)).isoformat()}


def test_ict_righe_sommano_il_totale():
    st = state.empty()
    st["ict"] = {"closed": [_ict(1, 1, 1.0), _ict(1, -1, -1.0), _ict(1, 0, -0.2, news=True, silent=True)]}
    text = report_card.build(st, SAT)
    assert "a favore del trend: 1 chiusi" in text
    assert "contro il trend: 1 chiusi" in text
    assert "trend laterale o assente: 1 chiusi" in text
    assert "di cui con dato USA alla rottura (già sopra): 1 chiusi" in text
    assert "di cui non segnalati per ritardo dei dati: 1" in text
    assert "Da quando è attivo: 3 chiusi" in text


def test_contatore_dati_con_etichetta_chiara():
    st = state.empty()
    st["errors"] = {"dati mancanti": 20}
    text = report_card.build(st, SAT)
    assert "download dati falliti (conteggio per strumento ed esecuzione): 20" in text
