"""Registro del day trade in sola registrazione: niente messaggi, niente ordini, esiti come nel backtest."""
from datetime import datetime

from cfdbot import daytrade, daytrade_registro as R
from cfdbot.daytrade import DaySignal, INSTRUMENTS, ROME, STOP_ATR, TARGET_ATR
from cfdbot.data import Bars, DataError

DAX = next(i for i in INSTRUMENTS if i.key == "dax")


def hourly(symbol, price=100.0, high_at=None, high=None):
    """Candele orarie di venerdì 11 dicembre, dalle 8 alle 17 ora di Roma, prezzo piatto."""
    times = [datetime(2026, 12, 11, h, tzinfo=ROME) for h in range(8, 18)]
    highs = [high if (high is not None and t.hour == high_at) else price for t in times]
    return Bars(symbol, times, [price] * 10, highs, [price] * 10, [price] * 10,
                last_price=price, last_price_time=times[-1])


def all_bars(**overrides):
    return {i.yahoo: overrides.get(i.key, hourly(i.yahoo)) for i in INSTRUMENTS}


def fetcher_from(bars_by_symbol, state=None):
    def fetch_fake(symbol, range_, interval):
        if state is not None and state.get("fail"):
            raise DataError("niente dati")
        return bars_by_symbol[symbol]
    return fetch_fake


def at(h, m=0, day=11):
    return datetime(2026, 12, day, h, m, tzinfo=ROME)


def test_nessun_messaggio_il_modulo_non_importa_le_notifiche():
    assert not hasattr(R, "notify")


def test_sessione_senza_segnale_registra_una_valutazione_per_strumento(monkeypatch):
    monkeypatch.setattr(R, "evaluate", lambda inst, bars, day: None)
    st = {}
    R.run_pass(at(10, 5), st, fetcher_from(all_bars()))
    rows = st["giorno"]["registro"]
    assert [r["strumento"] for r in rows] == ["dax", "eurusd"]
    assert all(r["tipo"] == "valutazione" and r["segnale"] is None for r in rows)
    assert list(st["giorno"]["visti"]) == ["2026-12-11|EU"]


def test_fuori_dalla_finestra_non_registra_nulla(monkeypatch):
    monkeypatch.setattr(R, "evaluate", lambda inst, bars, day: None)
    st = {}
    R.run_pass(at(12, 30), st, fetcher_from(all_bars()))
    assert st.get("giorno", {}).get("registro", []) == []


def test_la_stessa_sessione_non_si_registra_due_volte(monkeypatch):
    monkeypatch.setattr(R, "evaluate", lambda inst, bars, day: None)
    st = {}
    R.run_pass(at(10, 5), st, fetcher_from(all_bars()))
    R.run_pass(at(10, 30), st, fetcher_from(all_bars()))
    assert len(st["giorno"]["registro"]) == 2


def test_nel_fine_settimana_non_registra_nulla(monkeypatch):
    monkeypatch.setattr(R, "evaluate", lambda inst, bars, day: None)
    st = {}
    R.run_pass(at(10, 5, day=12), st, fetcher_from(all_bars()))   # sabato
    assert st.get("giorno", {}).get("registro", []) == []


def test_se_mancano_i_dati_la_sessione_si_riprova(monkeypatch):
    monkeypatch.setattr(R, "evaluate", lambda inst, bars, day: None)
    st, state = {}, {"fail": True}
    R.run_pass(at(10, 5), st, fetcher_from(all_bars(), state))
    assert st["giorno"]["registro"] == [] and st["giorno"]["visti"] == {}
    state["fail"] = False
    R.run_pass(at(10, 20), st, fetcher_from(all_bars(), state))
    assert len(st["giorno"]["registro"]) == 2


def test_segnale_si_chiude_a_target_come_nel_backtest(monkeypatch):
    def fake_evaluate(inst, bars, day):
        if inst.key != "dax":
            return None
        return DaySignal("dax", "LONG", [1, 1, 1], "forte", 100.0, 100.0 - STOP_ATR, 100.0 + TARGET_ATR, 1.0)

    monkeypatch.setattr(R, "evaluate", fake_evaluate)
    bars = all_bars(dax=hourly(DAX.yahoo, high_at=12, high=100.0 + TARGET_ATR + 0.5))
    fetch = fetcher_from(bars)
    st = {}

    R.run_pass(at(10, 5), st, fetch)
    segnali = [r for r in st["giorno"]["registro"] if r["tipo"] == "segnale"]
    assert len(segnali) == 1 and segnali[0]["stato"] == "aperto"

    R.run_pass(at(16, 0), st, fetch)     # sessione non ancora finita
    assert segnali[0]["stato"] == "aperto"

    R.run_pass(at(17, 40), st, fetch)    # dopo le 17:30
    chiuso = segnali[0]
    assert chiuso["stato"] == "chiuso" and chiuso["esito"] == "target"
    atteso = round((TARGET_ATR * 1.0 - DAX.spread) / (STOP_ATR * 1.0), 3)
    assert chiuso["R_netto"] == atteso


def test_l_esportazione_include_le_righe_del_giorno(tmp_path, monkeypatch):
    import json
    from cfdbot import ig_registro

    monkeypatch.setattr(R, "evaluate", lambda inst, bars, day: None)
    st = {"ig": {"registro": [{"tipo": "valutazione", "mercato": "oro"}]}}
    R.run_pass(at(10, 5), st, fetcher_from(all_bars()))
    path = tmp_path / "cfd_state.json"
    path.write_text(json.dumps(st), encoding="utf-8")
    tipi = [json.loads(riga)["tipo"] for riga in ig_registro.export_lines(path)]
    assert tipi == ["valutazione", "valutazione", "valutazione"]
