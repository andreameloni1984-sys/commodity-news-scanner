"""Regole di negoziazione IG in sola lettura. HTTP finto, nessuna rete."""
from cfdbot import ig_client
from cfdbot.ig_client import IGAPIError, IGClient, details_check, load_config

GOOD_ENV = {"IG_API_KEY": "key-123", "IG_USERNAME": "utente-demo", "IG_PASSWORD": "pwd-demo"}

GOLD_DETAILS = {
    "instrument": {"name": "Spot Gold ($1)", "currencies": [{"code": "USD"}], "valueOfOnePip": "1"},
    "dealingRules": {"minDealSize": {"value": 0.1, "unit": "POINTS"},
                     "maxDealSize": {"value": 1000.0},
                     "minNormalStopOrLimitDistance": {"value": 1.0, "unit": "POINTS"}},
    "snapshot": {"marketStatus": "TRADEABLE"},
}


class FakeResp:
    def __init__(self, status=200, payload=None, headers=None):
        self.status_code = status
        self._payload = payload or {}
        self.headers = headers or {}

    def json(self):
        return self._payload


class FakeHTTP:
    def __init__(self, known=None):
        self.known = known or {}
        self.gets = []

    def post(self, url, json=None, headers=None, timeout=None):
        return FakeResp(200, headers={"CST": "c", "X-SECURITY-TOKEN": "t"})

    def get(self, url, headers=None, timeout=None):
        self.gets.append((url, headers))
        if "/markets/" in url:
            epic = url.split("/markets/", 1)[1]
            if epic in self.known:
                return FakeResp(200, self.known[epic])
            return FakeResp(404)
        return FakeResp(200, {"accounts": [], "positions": []})


def test_market_details_maps_dealing_rules():
    http = FakeHTTP({"CS.D.CFEGOLD.CEB.IP": GOLD_DETAILS})
    client = IGClient(load_config(GOOD_ENV), http=http)
    client.login()
    d = client.market_details("CS.D.CFEGOLD.CEB.IP")
    assert d["min_deal_size"] == 0.1
    assert d["max_deal_size"] == 1000.0
    assert d["min_stop_or_profit_distance"] == 1.0
    assert d["currencies"] == ["USD"]
    assert d["margin_factor_pct"] is None  # il finto non ha il campo
    assert d["market_status"] == "TRADEABLE"
    assert d["bid"] is None and d["update_time"] is None  # campi assenti nel finto: restano None


def test_market_details_uses_version_3_and_no_order_endpoint():
    http = FakeHTTP({"CS.D.CFEGOLD.CEB.IP": GOLD_DETAILS})
    client = IGClient(load_config(GOOD_ENV), http=http)
    client.login()
    client.market_details("CS.D.CFEGOLD.CEB.IP")
    market_calls = [h for url, h in http.gets if "/markets/" in url]
    assert market_calls and market_calls[0]["Version"] == "3"


def test_details_check_reports_missing_epic_without_stopping():
    http = FakeHTTP({"CS.D.CFEGOLD.CEB.IP": GOLD_DETAILS})
    out = details_check(["CS.D.CFEGOLD.CEB.IP", "NON.ESISTE"], env=GOOD_ENV, http=http)
    lines = out.splitlines()
    assert len(lines) == 2
    assert "min_deal_size=0.1" in lines[0]
    assert lines[1].startswith("NON.ESISTE | errore:")


def test_details_check_output_has_no_credentials():
    http = FakeHTTP({"CS.D.CFEGOLD.CEB.IP": GOLD_DETAILS})
    out = details_check(["CS.D.CFEGOLD.CEB.IP"], env=GOOD_ENV, http=http)
    assert "pwd-demo" not in out and "key-123" not in out and "utente-demo" not in out


def test_balance_check_has_no_account_id():
    class BalanceCheckHTTP(FakeHTTP):
        def get(self, url, headers=None, timeout=None):
            if url.endswith("/accounts"):
                return FakeResp(200, {"accounts": [{"accountId": "SECRET-ID-1", "accountType": "SPREADBET",
                                                    "currency": "EUR", "preferred": True,
                                                    "balance": {"balance": 200.0, "available": 150.0}}]})
            return super().get(url, headers=headers, timeout=timeout)

    out = ig_client.balance_check(GOOD_ENV, http=BalanceCheckHTTP())
    assert "saldo 200.0" in out and "disponibile 150.0" in out and "valuta EUR" in out
    assert "SECRET-ID-1" not in out
