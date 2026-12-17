"""Test del client IG in sola lettura. Nessuna chiamata di rete: HTTP finto."""
import pytest

from cfdbot import ig_client
from cfdbot.ig_client import IGAPIError, IGClient, IGConfigError, load_config, run_check, search_check

GOOD_ENV = {
    "IG_API_KEY": "key-123",
    "IG_USERNAME": "utente-demo",
    "IG_PASSWORD": "pwd-segreta-demo",
}


class FakeResp:
    def __init__(self, status=200, payload=None, headers=None):
        self.status_code = status
        self._payload = payload or {}
        self.headers = headers or {}

    def json(self):
        return self._payload


class FakeHTTP:
    def __init__(self, login_status=200, accounts=None, positions=None):
        self.login_status = login_status
        self.accounts = accounts if accounts is not None else [{"accountId": "A1"}]
        self.positions = positions if positions is not None else []
        self.posts = []
        self.gets = []

    def post(self, url, json=None, headers=None, timeout=None):
        self.posts.append((url, json, headers))
        return FakeResp(self.login_status, headers={"CST": "cst-1", "X-SECURITY-TOKEN": "tok-1"})

    def get(self, url, headers=None, timeout=None):
        self.gets.append((url, headers))
        if url.endswith("/accounts"):
            return FakeResp(payload={"accounts": self.accounts})
        return FakeResp(payload={"positions": self.positions})


def test_load_config_accepts_demo_only():
    cfg = load_config({**GOOD_ENV, "IG_ENV": "demo"})
    assert cfg["base"] == "https://demo-api.ig.com/gateway/deal"


def test_load_config_defaults_to_demo_and_refuses_live():
    assert load_config(GOOD_ENV)["base"].startswith("https://demo-api.ig.com")
    with pytest.raises(IGConfigError):
        load_config({**GOOD_ENV, "IG_ENV": "live"})


def test_load_config_reports_only_missing_names():
    with pytest.raises(IGConfigError) as err:
        load_config({"IG_API_KEY": "key-123", "IG_USERNAME": "x", "IG_PASSWORD": ""})
    msg = str(err.value)
    assert "IG_PASSWORD" in msg
    assert "key-123" not in msg


def test_login_sends_identifier_password_and_api_key():
    http = FakeHTTP()
    client = IGClient(load_config(GOOD_ENV), http=http)
    client.login()
    url, body, headers = http.posts[0]
    assert url == "https://demo-api.ig.com/gateway/deal/session"
    assert body == {"identifier": "utente-demo", "password": "pwd-segreta-demo"}
    assert headers["X-IG-API-KEY"] == "key-123"
    assert headers["Version"] == "2"


def test_login_failure_does_not_leak_password():
    client = IGClient(load_config(GOOD_ENV), http=FakeHTTP(login_status=401))
    with pytest.raises(IGAPIError) as err:
        client.login()
    assert "401" in str(err.value)
    assert "pwd-segreta-demo" not in str(err.value)


def test_reads_require_login_first():
    client = IGClient(load_config(GOOD_ENV), http=FakeHTTP())
    with pytest.raises(IGAPIError):
        client.accounts()


def test_run_check_summarises_without_secrets():
    http = FakeHTTP(accounts=[{"accountId": "A1"}, {"accountId": "A2"}],
                    positions=[{"position": {}}])
    out = run_check(GOOD_ENV, http=http)
    assert out == "IG demo: login OK, 2 conti, 1 posizioni aperte"
    assert "pwd-segreta-demo" not in out
    assert "key-123" not in out


def test_only_login_uses_post_and_reads_are_get():
    http = FakeHTTP()
    run_check(GOOD_ENV, http=http)
    assert len(http.posts) == 1
    assert {url.rsplit("/", 1)[-1] for url, _ in http.gets} == {"accounts", "positions"}


def test_client_exposes_no_order_methods():
    forbidden = ("open", "close", "buy", "sell", "place", "create", "update", "delete", "order", "trade")
    public = [name for name in dir(IGClient) if not name.startswith("_")]
    for name in public:
        assert not name.lower().startswith(forbidden), name
    assert set(public) == {"login", "accounts", "positions", "search_markets", "market_details"}
    assert not hasattr(ig_client, "place_order")


from cfdbot.ig_client import build_order_payload  # noqa: E402


def _payload(**over):
    args = dict(epic="EPIC-TEST", direction="SELL", size=0.5, currency="usd",
                stop_distance=20.0, limit_distance=30.0)
    args.update(over)
    return build_order_payload(**args)


def test_order_payload_has_stop_and_limit_and_no_network():
    p = _payload()
    assert p == {
        "epic": "EPIC-TEST", "direction": "SELL", "size": 0.5, "orderType": "MARKET",
        "currencyCode": "USD", "expiry": "DFB", "forceOpen": True, "guaranteedStop": False,
        "stopDistance": 20.0, "limitDistance": 30.0,
    }


@pytest.mark.parametrize("over", [
    {"stop_distance": 0},
    {"stop_distance": -1},
    {"limit_distance": 0},
    {"direction": "HOLD"},
    {"size": 0},
    {"size": 2.0},
    {"epic": "  "},
    {"currency": ""},
])
def test_order_payload_rejects_invalid_input(over):
    with pytest.raises(IGConfigError):
        _payload(**over)


def test_order_builder_is_not_on_the_client():
    assert not hasattr(IGClient, "build_order_payload")
    assert not hasattr(IGClient, "place_order")


class SearchHTTP(FakeHTTP):
    def get(self, url, headers=None, timeout=None):
        self.gets.append((url, headers))
        if "/markets?searchTerm=" in url:
            return FakeResp(payload={"markets": [
                {"epic": "EP-OIL-1", "instrumentName": "Crude Oil", "instrumentType": "COMMODITIES", "expiry": "DFB", "bid": 80.1},
            ]})
        return FakeResp(payload={})


def test_search_returns_only_market_fields_and_uses_get():
    http = SearchHTTP()
    out = search_check("oil", GOOD_ENV, http=http)
    assert out == "EP-OIL-1 | Crude Oil | COMMODITIES | DFB"
    assert len(http.posts) == 1  # solo il login
    assert [u for u, _ in http.gets] == [u for u, _ in http.gets if "/markets?searchTerm=oil" in u]
    assert "pwd-segreta-demo" not in out and "key-123" not in out


def test_search_without_results_says_so():
    class Empty(SearchHTTP):
        def get(self, url, headers=None, timeout=None):
            self.gets.append((url, headers))
            return FakeResp(payload={"markets": []})
    assert search_check("zzz", GOOD_ENV, http=Empty()) == "nessun mercato per 'zzz'"


class ErrorHTTP(FakeHTTP):
    def __init__(self, status, payload):
        super().__init__()
        self._status, self._payload = status, payload

    def post(self, url, json=None, headers=None, timeout=None):
        self.posts.append((url, json, headers))
        return FakeResp(self._status, payload=self._payload)


def test_login_error_shows_ig_error_code_but_no_credentials():
    client = IGClient(load_config(GOOD_ENV), http=ErrorHTTP(400, {"errorCode": "error.security.invalid-details"}))
    with pytest.raises(IGAPIError) as err:
        client.login()
    msg = str(err.value)
    assert "HTTP 400 (error.security.invalid-details)" in msg
    assert "pwd-segreta-demo" not in msg and "utente-demo" not in msg


def test_login_error_without_json_still_reports_status():
    class NoJSON(FakeResp):
        def json(self):
            raise ValueError("no json")
    http = FakeHTTP()
    http.post = lambda url, json=None, headers=None, timeout=None: NoJSON(500)
    with pytest.raises(IGAPIError) as err:
        IGClient(load_config(GOOD_ENV), http=http).login()
    assert str(err.value) == "login fallito: HTTP 500"


class PricesHTTP(FakeHTTP):
    def get(self, url, headers=None, timeout=None):
        self.gets.append((url, headers))
        if "/prices/" in url:
            if "EF.D.ENIIM" in url:
                return FakeResp(403, {"errorCode": "error.public-api.exceeded-account-historical-data-allowance"})
            return FakeResp(payload={"prices": [{}, {}], "allowance": {"remainingAllowance": 4321}})
        return super().get(url, headers=headers, timeout=timeout)


def test_prices_check_reports_each_epic_with_ig_error_code_and_only_reads():
    http = PricesHTTP()
    lines = ig_client.prices_check(["CS.D.CFEGOLD.CEB.IP", "EF.D.ENIIM.CASH.IP"], GOOD_ENV, http=http).splitlines()
    assert lines[0] == "CS.D.CFEGOLD.CEB.IP | barre=2 | allowance residua=4321"
    assert "HTTP 403 (error.public-api.exceeded-account-historical-data-allowance)" in lines[1]
    price_urls = [url for url, _ in http.gets if "/prices/" in url]
    assert price_urls and all(url.endswith("/DAY/10") for url in price_urls)
    assert http.posts and len(http.posts) == 1   # solo il login è in POST


def test_transazioni_stampa_le_operazioni_senza_identificativi_di_conto(monkeypatch):
    from cfdbot import ig_exec

    env = {"IG_ENV": "demo", "IG_API_KEY": "k", "IG_USERNAME": "u", "IG_PASSWORD": "p"}
    monkeypatch.setattr(ig_exec.IGExec, "login", lambda self: None)
    monkeypatch.setattr(ig_exec.IGExec, "transactions", lambda self, span_seconds=0: [
        {"dateUtc": "2026-12-13T09:00:00", "instrumentName": "Oro", "reference": "R1", "cashTransaction": None,
         "size": 0.1, "openLevel": 3700, "closeLevel": 3710, "profitAndLoss": "EUR 1,00", "accountId": "SEGRETO"}])
    out = ig_exec.transactions_check(env=env)
    assert "Oro | R1" in out and "risultato EUR 1,00" in out and "SEGRETO" not in out
    monkeypatch.setattr(ig_exec.IGExec, "transactions", lambda self, span_seconds=0: [])
    assert ig_exec.transactions_check(env=env).startswith("nessuna operazione")


def test_statistica_weekend_porta_il_petrolio_da_centesimi_a_dollari():
    from datetime import datetime, timezone

    from cfdbot import ig_weekend
    from cfdbot.data import Bars

    t = [datetime(2026, 12, 12, tzinfo=timezone.utc)]
    bars = Bars("X", t, [7650.0], [7700.0], [7600.0], [7660.0])
    scaled = ig_weekend.scale(bars, 100.0)
    assert scaled.close == [76.6] and scaled.high == [77.0] and scaled.low == [76.0]
    assert ig_weekend.scale(bars, 1.0) is bars


def test_analisi_oraria_weekend_spread_ampiezza_e_variazione_ven_dom():
    from cfdbot import ig_weekend as W

    def candela(when, bid, ask):
        q = {"bid": bid, "ask": ask}
        return {"snapshotTimeUTC": when, "openPrice": q, "highPrice": q, "lowPrice": q, "closePrice": q}

    prezzi = [candela("2026-12-11T20:00:00", 99, 101),    # venerdì, medio 100
              candela("2026-12-13T20:00:00", 109, 111),   # domenica, medio 110
              candela("2026-12-14T09:00:00", 110, 111)]   # lunedì, feriale
    s = W.hourly_stats(W.hourly_rows(prezzi))
    assert s["ore_weekend"] == 1 and s["ore_feriali"] == 2
    assert s["spread_weekend"] == pytest.approx(2 / 110)      # ask-bid sopra il medio della domenica
    assert s["settimane"] == 1
    assert s["movimento_ven_dom"] == pytest.approx(0.10)


class MarketHTTP(FakeHTTP):
    """IG restituisce i numeri del mercato come stringhe, come sul conto demo."""

    def get(self, url, headers=None, timeout=None):
        self.gets.append((url, headers))
        return FakeResp(payload={
            "instrument": {"name": "Gold", "valueOfOnePip": "0.1", "marginFactor": "5", "marginFactorUnit": "PERCENTAGE"},
            "dealingRules": {
                "minDealSize": {"value": "0.5"},
                "maxDealSize": {"value": "100.0"},
                "minNormalStopOrLimitDistance": {"value": "3.0"},
            },
            "snapshot": {"bid": "3700.5", "offer": "3701.1", "marketStatus": "TRADEABLE"},
        })


def test_market_details_turns_ig_string_numbers_into_floats():
    client = IGClient(load_config(GOOD_ENV), http=MarketHTTP())
    client.login()
    dati = client.market_details("CS.D.GOLD.CFD.IP")
    assert dati["value_of_one_pip"] == 0.1
    assert dati["margin_factor_pct"] == 5.0
    assert dati["min_deal_size"] == 0.5
    assert dati["max_deal_size"] == 100.0
    assert dati["min_stop_or_profit_distance"] == 3.0
    assert dati["bid"] == 3700.5
    assert dati["offer"] == 3701.1
    # il prodotto che fallva su Stella: prezzo * valueOfOnePip
    assert dati["offer"] * dati["value_of_one_pip"] > 0


def test_numero_accepts_numbers_strings_and_nothing_else():
    assert ig_client.numero("1.25") == 1.25
    assert ig_client.numero(2) == 2.0
    assert ig_client.numero(None) is None
    assert ig_client.numero(True) is None
    assert ig_client.numero("n/d") is None
