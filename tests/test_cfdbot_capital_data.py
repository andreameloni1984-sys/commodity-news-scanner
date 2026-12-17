"""Capital.com come prima fonte di prezzi in data.fetch: solo letture, con ripiego sulle fonti precedenti."""
from datetime import datetime, timezone

import pytest

from cfdbot import data


class Resp:
    def __init__(self, status=200, body=None, headers=None):
        self.status_code, self._body, self.headers = status, body or {}, headers or {}

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise data.requests.HTTPError(f"HTTP {self.status_code}")


class FakeHttp:
    def __init__(self, prices=None, login_status=200, price_status=200):
        self.calls, self.prices = [], prices or []
        self.login_status, self.price_status = login_status, price_status

    def post(self, url, json=None, headers=None, timeout=None):
        self.calls.append(("POST", url))
        return Resp(self.login_status, headers={"CST": "cst1", "X-SECURITY-TOKEN": "tok1"})

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append(("GET", url, params))
        return Resp(self.price_status, {"prices": self.prices})


def _candela(stamp, bid, ask):
    node = {"bid": bid, "ask": ask}
    return {"snapshotTimeUTC": stamp, "openPrice": node, "highPrice": node, "lowPrice": node, "closePrice": node}


@pytest.fixture(autouse=True)
def _sessione_pulita(monkeypatch):
    data._CAPITAL_SESSION.clear()
    for nome in ("CAPITAL_API_KEY", "CAPITAL_IDENTIFIER", "CAPITAL_PASSWORD"):
        monkeypatch.delenv(nome, raising=False)
    monkeypatch.setattr(data, "_save_cache", lambda *args, **kwargs: None)
    yield
    data._CAPITAL_SESSION.clear()


def _credenziali(monkeypatch):
    monkeypatch.setenv("CAPITAL_API_KEY", "chiave-di-prova")
    monkeypatch.setenv("CAPITAL_IDENTIFIER", "utente-di-prova")
    monkeypatch.setenv("CAPITAL_PASSWORD", "password-di-prova")


def test_senza_credenziali_non_chiama_capital():
    http = FakeHttp()
    assert data._capital("GC=F", "2y", "1d", http) is None
    assert http.calls == []


def test_simboli_e_intervalli_non_mappati_non_chiamano_capital(monkeypatch):
    _credenziali(monkeypatch)
    http = FakeHttp()
    assert data._capital("EURUSD=X", "2y", "1d", http) is None
    assert data._capital("GC=F", "2y", "1mo", http) is None
    assert http.calls == []


def test_legge_le_barre_a_punto_medio_e_salta_il_fine_settimana(monkeypatch):
    _credenziali(monkeypatch)
    http = FakeHttp(prices=[
        _candela("2026-12-11T00:00:00", 3600.0, 3602.0),   # venerdì
        _candela("2026-12-12T00:00:00", 3605.0, 3607.0),   # sabato: scartata
        _candela("2026-12-14T00:00:00", 3610.0, 3612.0),   # lunedì
    ])
    bars = data._capital("GC=F", "2y", "1d", http)
    assert bars.source == "capital"
    assert bars.close == [3601.0, 3611.0]
    assert bars.last_price == 3611.0
    assert http.calls[0][0] == "POST"
    assert http.calls[1][1].endswith("/prices/GOLD")
    assert http.calls[1][2] == {"resolution": "DAY", "max": 732}


def test_la_sessione_viene_riusata_tra_due_chiamate(monkeypatch):
    _credenziali(monkeypatch)
    http = FakeHttp(prices=[_candela("2026-12-14T00:00:00", 3610.0, 3612.0)])
    data._capital("GC=F", "2y", "1d", http)
    data._capital("CL=F", "2y", "1d", http)
    assert [c[0] for c in http.calls].count("POST") == 1


def test_sessione_scaduta_viene_dimenticata_e_l_errore_torna_alla_catena(monkeypatch):
    _credenziali(monkeypatch)
    http = FakeHttp(prices=[], price_status=401)
    data._CAPITAL_SESSION.update({"X-CAP-API-KEY": "x", "CST": "c", "X-SECURITY-TOKEN": "t"})
    with pytest.raises(data.requests.HTTPError):
        data._capital("GC=F", "2y", "1d", http)
    assert data._CAPITAL_SESSION == {}


def test_fetch_prova_capital_per_prima(monkeypatch):
    sentinella = object()

    def capital_ok(symbol, range_, interval, http):
        return sentinella

    def mai(*args, **kwargs):
        raise AssertionError("una fonte successiva non doveva essere chiamata")

    monkeypatch.setattr(data, "_capital", capital_ok)
    monkeypatch.setattr(data, "_oanda", mai)
    monkeypatch.setattr(data, "_twelvedata", mai)
    monkeypatch.setattr(data, "_kraken", mai)
    assert data.fetch("GC=F", "2y", "1d") is sentinella


def test_se_capital_fallisce_la_catena_continua_con_la_fonte_successiva(monkeypatch):
    sentinella = object()

    def capital_guasto(symbol, range_, interval, http):
        raise data.DataError("Capital: login HTTP 401")

    monkeypatch.setattr(data, "_capital", capital_guasto)
    monkeypatch.setattr(data, "_oanda", lambda *args, **kwargs: None)
    monkeypatch.setattr(data, "_twelvedata", lambda *args, **kwargs: sentinella)
    assert data.fetch("GC=F", "2y", "1d") is sentinella


class _Barre:
    def __init__(self, n):
        self.close = [1.0] * n


def test_il_log_dice_quale_fonte_ha_dato_il_prezzo(monkeypatch, caplog):
    # Il nome della funzione è quello che finisce nel log (source.__name__[1:]): per questo si chiama _capital.
    def _capital(symbol, range_, interval, http):
        return _Barre(3)

    monkeypatch.setattr(data, "_capital", _capital)
    with caplog.at_level("INFO", logger="cfdbot.data"):
        data.fetch("GC=F", "2y", "1d")
    messaggi = [r.getMessage() for r in caplog.records if r.name == "cfdbot.data"]
    assert "GC=F: prezzi da capital (3 barre, 1d)" in messaggi, messaggi


def test_il_ripiego_su_una_fonte_successiva_e_visibile_nel_log(monkeypatch, caplog):
    def _capital(symbol, range_, interval, http):
        raise data.DataError("Capital: login HTTP 401")

    def _oanda(*args, **kwargs):
        return None

    def _twelvedata(*args, **kwargs):
        return _Barre(1)

    monkeypatch.setattr(data, "_capital", _capital)
    monkeypatch.setattr(data, "_oanda", _oanda)
    monkeypatch.setattr(data, "_twelvedata", _twelvedata)
    with caplog.at_level("INFO", logger="cfdbot.data"):
        data.fetch("GC=F", "2y", "1d")
    messaggi = [r.getMessage() for r in caplog.records if r.name == "cfdbot.data"]
    assert any(m.startswith("GC=F: fonte capital non disponibile") for m in messaggi), messaggi
    assert "GC=F: prezzi da twelvedata (1 barre, 1d)" in messaggi, messaggi
