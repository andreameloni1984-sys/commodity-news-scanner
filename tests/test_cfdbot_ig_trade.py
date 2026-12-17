"""Gagarin su IG demo: barre IG, apertura dei segnali, chiusura da stop o target."""
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from cfdbot import ig_trade as T
from cfdbot import strategy
from cfdbot.ig_client import IGAPIError, IGConfigError, IGPermessoError
from cfdbot.ig_exec import exec_config, to_bars

NOW = datetime(2026, 12, 10, 18, 0, tzinfo=timezone.utc)
GOLD = T.MARKETS["oro"]


def _row(day, mid):
    stamp = (datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(days=day)).strftime("%Y-%m-%dT00:00:00")
    node = {"bid": mid - 0.5, "ask": mid + 0.5}
    return {"snapshotTimeUTC": stamp, "openPrice": node, "highPrice": node, "lowPrice": node,
            "closePrice": node}


def _history(n, start=3000.0):
    return [_row(i, start + i * 0.5) for i in range(n)]


class FakeClient:
    def __init__(self, status="TRADEABLE", bid=3701.0, offer=3702.0, prices=None, allowance=5000,
                 confirm=None, open_deals=None, transactions=None):
        self.status, self.bid, self.offer = status, bid, offer
        self.prices = prices if prices is not None else _history(260)
        self.allowance = allowance
        self.confirm_result = confirm or {"dealStatus": "ACCEPTED", "dealId": "DEAL1"}
        self._open = open_deals or []
        self._transactions = transactions or []
        self.price_calls, self.opened, self.closed = [], [], []

    def login(self):
        pass

    def daily_prices(self, epic, num):
        self.price_calls.append((epic, num))
        return self.prices[-num:], self.allowance

    def market_details(self, epic):
        return {"market_status": self.status, "bid": self.bid, "offer": self.offer,
                "value_of_one_pip": 1.0, "margin_factor_pct": 5.0, "min_deal_size": 0.1,
                "min_stop_or_profit_distance": 1.0}

    def open_position(self, body):
        self.opened.append(body)
        deal_id = self.confirm_result.get("dealId")
        if deal_id:   # IG mostra la posizione appena aperta tra le posizioni aperte
            self._open.append({"dealId": deal_id})
        return body["dealReference"]

    def close_position(self, body):
        self.closed.append(body)
        return "CLOSE1"

    def confirm(self, ref):
        return self.confirm_result

    def open_deals(self):
        return list(self._open)

    def transactions(self, span_seconds=0):
        return list(self._transactions)


def _setup(direction="LONG", atr=5.0):
    return strategy.Setup(direction, "breakout", 3700.0, atr, ["test"])


def test_to_bars_uses_mid_price_sorted_and_skips_missing_rows():
    rows = [_row(2, 3002.0), {"snapshotTimeUTC": "2026-01-01T00:00:00"}, _row(1, 3001.0)]
    bars = to_bars("CS.D.CFEGOLD.CEB.IP", rows)
    assert len(bars) == 2
    assert bars.close == [3001.0, 3002.0]
    assert bars.source == "ig"


def test_bars_are_cached_and_not_requested_again_the_same_day():
    st, client = {}, FakeClient()
    T.refresh_bars(client, st, GOLD, NOW)
    T.refresh_bars(client, st, GOLD, NOW + timedelta(hours=1))
    assert client.price_calls == [(GOLD.epic, T.BARS_FULL)]


def test_daily_refresh_asks_only_for_the_latest_bars():
    st, client = {}, FakeClient()
    T.refresh_bars(client, st, GOLD, NOW)
    T.refresh_bars(client, st, GOLD, NOW + timedelta(days=1))
    assert client.price_calls[-1] == (GOLD.epic, T.BARS_REFRESH)
    assert len(T._ig_state(st)["bars"][GOLD.key]["time"]) <= T.BARS_FULL


def test_low_allowance_keeps_the_cache_and_stops_updating():
    st = {}
    T.refresh_bars(FakeClient(), st, GOLD, NOW)
    before = dict(T._ig_state(st)["bars"][GOLD.key])
    client = FakeClient(allowance=10)
    bars = T.refresh_bars(client, st, GOLD, NOW + timedelta(days=1))
    assert T._ig_state(st)["bars"][GOLD.key] == before   # nessun aggiornamento con allowance bassa
    assert len(bars) == len(before["time"])


def test_long_signal_opens_a_buy_with_strategy_distances():
    st, client = {}, FakeClient()
    outcome, text = T.execute(client, st, GOLD, _setup("LONG", atr=5.0), 1.1, NOW)
    assert outcome == "aperta", text
    body = client.opened[0]
    assert body["direction"] == "BUY"
    assert body["stopDistance"] == pytest.approx(7.5, rel=0.01)   # 1,5 ATR di 5
    assert body["limitDistance"] == pytest.approx(10.0, rel=0.01)  # 2 ATR di 5
    assert body["forceOpen"] is True and body["guaranteedStop"] is False
    assert body["orderType"] == "MARKET" and body["expiry"] == "-"
    trade = T._ig_state(st)["trades"][0]
    assert trade["dealId"] == "DEAL1" and trade["entry_ig"] == pytest.approx(3701.5)


def test_short_signal_opens_a_sell():
    st, client = {}, FakeClient()
    outcome, _ = T.execute(client, st, GOLD, _setup("SHORT"), 1.1, NOW)
    assert outcome == "aperta"
    assert client.opened[0]["direction"] == "SELL"


def test_every_signal_opens_and_sizes_from_the_free_capital():
    st, client = {}, FakeClient()
    T.execute(client, st, GOLD, _setup("LONG"), 1.1, NOW)
    T.execute(client, st, GOLD, _setup("LONG"), 1.1, NOW)
    first, second = client.opened
    assert second["size"] <= first["size"]
    assert len(T._ig_state(st)["trades"]) == 2


def test_market_closed_asks_to_retry_and_places_nothing():
    st, client = {}, FakeClient(status="EDITS_ONLY")
    outcome, text = T.execute(client, st, GOLD, _setup(), 1.1, NOW)
    assert outcome == "attesa" and "non negoziabile" in text
    assert client.opened == []


def test_budget_below_minimum_is_skipped_not_rounded_up():
    st = {}
    client = FakeClient()
    brent = T.MARKETS["brent"]
    with patch.object(client, "market_details", return_value={
            "market_status": "TRADEABLE", "bid": 8900.0, "offer": 8902.0, "value_of_one_pip": 10.0,
            "margin_factor_pct": 10.0, "min_deal_size": 1.0, "min_stop_or_profit_distance": 12.0}):
        outcome, text = T.execute(client, st, brent, _setup(atr=10.0), 1.1, NOW)
    assert outcome == "saltato" and "richiede" in text
    assert client.opened == []


def test_position_closed_by_stop_or_target_is_removed_and_reported():
    st = {}
    T._ig_state(st)["trades"] = [{"key": "oro", "direction": "BUY", "dealId": "DEAL1",
                                  "dealReference": "R1", "opened_at": NOW.isoformat(),
                                  "entry_ig": 3701.5, "margin_eur": 40.0}]
    messages = []
    T.maintain(FakeClient(open_deals=[]), st, NOW + timedelta(hours=2), messages.append)
    assert T._ig_state(st)["trades"] == []
    assert any("stop o target" in m for m in messages)


def _bars_cache(first, last):
    """Barre giornaliere in cache, una per giorno, nella forma che scrive refresh_bars."""
    days = [first + timedelta(days=i) for i in range((last - first).days + 1)]
    n = len(days)
    return {"fetched": NOW.isoformat(), "time": [d.strftime("%Y-%m-%dT00:00:00+00:00") for d in days],
            "open": [3000.0] * n, "high": [3001.0] * n, "low": [2999.0] * n,
            "close": [3000.0 + i for i in range(n)]}


def _acquisto_del_giorno(giorno):
    return {"key": "oro", "direction": "BUY", "size": 0.5, "dealId": "DEAL1", "dealReference": "R1",
            "opened_at": datetime(2026, 12, giorno, 18, 0, tzinfo=timezone.utc).isoformat(),
            "entry_ig": 3701.5, "margin_eur": 40.0}


def _stato_con_barre(trade, ultimo_giorno=datetime(2026, 12, 10, tzinfo=timezone.utc)):
    """Stato con una posizione e le barre in cache; l'ultima barra è quella di oggi, ancora in formazione."""
    st = {}
    T._ig_state(st)["trades"] = [trade]
    T._ig_state(st)["bars"]["oro"] = _bars_cache(datetime(2026, 11, 25, tzinfo=timezone.utc), ultimo_giorno)
    return st


@pytest.mark.parametrize("giorno_apertura, chiusa", [(4, True), (5, False), (9, False)])
def test_position_is_closed_at_market_after_five_trading_days(giorno_apertura, chiusa):
    # Aperta il 4: dal 5 al 9 ci sono 5 barre complete, la barra di oggi (10) non conta.
    st = _stato_con_barre(_acquisto_del_giorno(giorno_apertura))
    client = FakeClient(open_deals=[{"dealId": "DEAL1"}])
    T.maintain(client, st, NOW, lambda m: None)
    attesa = [{"dealId": "DEAL1", "direction": "SELL", "size": 0.5, "orderType": "MARKET"}]
    assert (client.closed == attesa) == chiusa


def test_closed_at_market_is_reported_once_ig_no_longer_lists_it():
    st = _stato_con_barre(_acquisto_del_giorno(4))
    T.maintain(FakeClient(open_deals=[{"dealId": "DEAL1"}]), st, NOW, lambda m: None)
    assert len(T._ig_state(st)["trades"]) == 1   # resta in elenco finché IG non conferma la chiusura
    messages = []
    T.maintain(FakeClient(open_deals=[]), st, NOW + timedelta(hours=1), messages.append)
    assert T._ig_state(st)["trades"] == []
    assert any("chiusa a mercato dopo 5 giorni di borsa" in m for m in messages)
    chiusure = [r for r in T._ig_state(st)["registro"] if r["tipo"] == "chiusura"]
    assert [r["motivo"] for r in chiusure] == ["tempo"]


def test_rejected_close_keeps_the_position_and_retries_next_pass():
    st = _stato_con_barre(_acquisto_del_giorno(4))
    client = FakeClient(open_deals=[{"dealId": "DEAL1"}])
    client.confirm_result = {"dealStatus": "REJECTED", "reason": "MARKET_CLOSED"}
    T.maintain(client, st, NOW, lambda m: None)
    assert len(client.closed) == 1
    assert not T._ig_state(st)["trades"][0].get("chiusura_tentata")
    assert any(r["tipo"] == "chiusura_non_riuscita" and r["errore"] == "MARKET_CLOSED"
               for r in T._ig_state(st)["registro"])
    T.maintain(client, st, NOW + timedelta(hours=1), lambda m: None)
    assert len(client.closed) == 2


def test_close_refused_by_ig_error_is_logged_and_the_position_is_kept():
    class ChiusuraRifiutata(FakeClient):
        def close_position(self, body):
            raise IGAPIError("chiusura: HTTP 500")

    st = _stato_con_barre(_acquisto_del_giorno(4))
    T.maintain(ChiusuraRifiutata(open_deals=[{"dealId": "DEAL1"}]), st, NOW, lambda m: None)
    assert len(T._ig_state(st)["trades"]) == 1
    assert any(r["tipo"] == "chiusura_non_riuscita" for r in T._ig_state(st)["registro"])


def test_no_time_exit_without_daily_bars_in_cache():
    st = {}
    T._ig_state(st)["trades"] = [_acquisto_del_giorno(4)]
    client = FakeClient(open_deals=[{"dealId": "DEAL1"}])
    T.maintain(client, st, NOW + timedelta(days=10), lambda m: None)
    assert client.closed == []
    assert len(T._ig_state(st)["trades"]) == 1


def test_run_pass_opens_once_per_completed_bar():
    st = {}
    client = FakeClient()
    cfg = {"base": "x", "api_key": "k", "username": "u", "password": "p"}
    messages = []
    with patch.object(T, "exec_config", return_value=cfg), \
            patch.object(T.strategy, "evaluate", side_effect=lambda bars: (
                _setup("LONG") if len(bars) >= strategy.MIN_BARS else None)):
        T.run_pass(NOW, st, 1.1, messages.append, client_factory=lambda c: client)
        T.run_pass(NOW + timedelta(hours=1), st, 1.1, messages.append, client_factory=lambda c: client)
    opened_keys = [t["key"] for t in T._ig_state(st)["trades"]]
    assert opened_keys.count("oro") == 1
    assert len(client.opened) == len(opened_keys)


def test_run_pass_does_nothing_without_configuration():
    client = FakeClient()
    with patch.object(T, "exec_config", return_value=None):
        T.run_pass(NOW, {}, 1.1, lambda m: None, client_factory=lambda c: client)
    assert client.price_calls == [] and client.opened == []


def test_registry_keeps_every_evaluation_and_every_order():
    st = {}
    client = FakeClient()
    cfg = {"base": "x", "api_key": "k", "username": "u", "password": "p"}
    with patch.object(T, "exec_config", return_value=cfg), \
            patch.object(T.strategy, "evaluate", side_effect=lambda bars: (
                _setup("LONG") if bars.symbol == "oro" and len(bars) >= strategy.MIN_BARS else None)):
        T.run_pass(NOW, st, 1.1, lambda m: None, client_factory=lambda c: client)
    reg = T._ig_state(st)["registro"]
    valutazioni = {r["mercato"]: r["direzione"] for r in reg if r["tipo"] == "valutazione"}
    assert set(valutazioni) == set(T.MARKETS)
    assert valutazioni["oro"] == "LONG" and valutazioni["wti"] is None
    ordini = [r for r in reg if r["tipo"] == "ordine"]
    assert [(o["mercato"], o["esito"]) for o in ordini] == [("oro", "aperta")]
    assert ordini[0]["dealReference"] == client.opened[0]["dealReference"]
    assert ordini[0]["capitale_libero_eur"] == 200.0
    assert (ordini[0]["bid_ig"], ordini[0]["offer_ig"]) == (3701.0, 3702.0)
    assert "letto_alle" in ordini[0]


def test_registry_keeps_skipped_orders_with_their_reason():
    st = {}
    client = FakeClient()
    cfg = {"base": "x", "api_key": "k", "username": "u", "password": "p"}
    with patch.object(client, "market_details", return_value={
            "market_status": "TRADEABLE", "bid": 8900.0, "offer": 8902.0, "value_of_one_pip": 10.0,
            "margin_factor_pct": 10.0, "min_deal_size": 1.0, "min_stop_or_profit_distance": 12.0}), \
            patch.object(T, "exec_config", return_value=cfg), \
            patch.object(T.strategy, "evaluate", side_effect=lambda bars: (
                _setup("LONG", atr=10.0) if bars.symbol == "brent" else None)):
        T.run_pass(NOW, st, 1.1, lambda m: None, client_factory=lambda c: client)
    ordini = [r for r in T._ig_state(st)["registro"] if r["tipo"] == "ordine"]
    assert [(o["mercato"], o["esito"]) for o in ordini] == [("brent", "non eseguita")]
    assert "richiede" in ordini[0]["motivo"]
    assert client.opened == []


def test_registry_keeps_closures_with_entry_and_reason():
    st = {}
    T._ig_state(st)["trades"] = [{"key": "oro", "epic": "CS.D.CFEGOLD.CEB.IP", "direction": "BUY",
                                  "size": 0.2, "dealId": "DEAL1", "dealReference": "R1",
                                  "opened_at": NOW.isoformat(), "entry_ig": 3701.5, "margin_eur": 40.0}]
    T.maintain(FakeClient(open_deals=[]), st, NOW + timedelta(hours=2), lambda m: None)
    chiusure = [r for r in T._ig_state(st)["registro"] if r["tipo"] == "chiusura"]
    assert len(chiusure) == 1
    assert (chiusure[0]["mercato"], chiusure[0]["motivo"], chiusure[0]["entry_ig"]) == (
        "oro", "stop o target", 3701.5)


def test_registry_keeps_each_account_transaction_once():
    st = {}
    rows = [
        {"reference": "A", "cashTransaction": False, "dateUtc": "2026-12-10T19:00:00",
         "profitAndLoss": "EUR 3.20", "instrumentName": "Gold"},
        {"reference": "B", "cashTransaction": True, "dateUtc": "2026-12-10T19:00:00",
         "profitAndLoss": "EUR 100.00"},
        {"reference": "C", "cashTransaction": False, "dateUtc": "2026-12-09T10:00:00",
         "profitAndLoss": "EUR 50.00"},
    ]
    client = FakeClient(transactions=rows)
    T.refresh_ledger(client, st, NOW)
    T.refresh_ledger(client, st, NOW)
    reg = T._ig_state(st)["registro"]
    assert [r["tipo"] for r in reg] == ["transazione", "movimento_conto"]
    assert reg[0]["riga"]["reference"] == "A"


def test_exec_is_off_by_default_and_refuses_live():
    assert exec_config({}) is None
    with pytest.raises(IGConfigError):
        exec_config({"IG_TRADING": "on", "IG_ENV": "live", "IG_API_KEY": "k",
                     "IG_USERNAME": "u", "IG_PASSWORD": "p"})
    assert exec_config({"IG_TRADING": "on", "IG_API_KEY": "k", "IG_USERNAME": "u"}) is None


class NoEquityDataClient(FakeClient):
    def daily_prices(self, epic, num):
        if epic == T.MARKETS["eni"].epic:
            raise IGPermessoError("/prices/EF.D.ENIIM.CASH.IP/DAY/260: permesso negato dal conto IG "
                                  "(unauthorised.access.to.equity.exception)")
        return super().daily_prices(epic, num)


def test_registry_keeps_a_market_without_ig_data_once_a_day(caplog):
    st = {}
    client = NoEquityDataClient()
    cfg = {"base": "x", "api_key": "k", "username": "u", "password": "p"}
    with patch.object(T, "exec_config", return_value=cfg), \
            patch.object(T.strategy, "evaluate", return_value=None), \
            caplog.at_level("INFO", logger="cfdbot.ig"):
        T.run_pass(NOW, st, 1.1, lambda m: None, client_factory=lambda c: client)
        T.run_pass(NOW + timedelta(hours=1), st, 1.1, lambda m: None, client_factory=lambda c: client)
        T.run_pass(NOW + timedelta(days=1), st, 1.1, lambda m: None, client_factory=lambda c: client)
    eni = [r for r in T._ig_state(st)["registro"] if r["tipo"] == "valutazione" and r.get("mercato") == "eni"]
    assert [r["esito"] for r in eni] == ["dati IG non disponibili", "dati IG non disponibili"]
    assert "equity" in eni[0]["motivo"]
    # Il permesso negato non è un errore del bot: nessun ERROR a ogni giro.
    assert not [r for r in caplog.records if r.levelname == "ERROR" and "eni" in r.getMessage()]


def test_other_ig_errors_are_still_logged_as_errors(caplog):
    class BrokenClient(FakeClient):
        def daily_prices(self, epic, num):
            if epic == T.MARKETS["oro"].epic:
                raise IGAPIError("/prices/oro: HTTP 500")
            return super().daily_prices(epic, num)

    cfg = {"base": "x", "api_key": "k", "username": "u", "password": "p"}
    with patch.object(T, "exec_config", return_value=cfg), \
            patch.object(T.strategy, "evaluate", return_value=None), \
            caplog.at_level("ERROR", logger="cfdbot.ig"):
        T.run_pass(NOW, {}, 1.1, lambda m: None, client_factory=lambda c: BrokenClient())
    assert any(r.levelname == "ERROR" and "oro" in r.getMessage() for r in caplog.records)


def test_403_unauthorised_is_a_permission_error_and_other_errors_are_not():
    from cfdbot.ig_client import errore_http

    class Risposta:
        def __init__(self, status, code):
            self.status_code, self._code = status, code

        def json(self):
            return {"errorCode": self._code} if self._code else {}

    permesso = errore_http(Risposta(403, "unauthorised.access.to.equity.exception"), "/prices/eni")
    assert isinstance(permesso, IGPermessoError)
    assert "permesso negato" in str(permesso)
    assert not isinstance(errore_http(Risposta(500, ""), "/prices/oro"), IGPermessoError)
    assert not isinstance(errore_http(Risposta(403, "error.security.invalid-details"), "/x"), IGPermessoError)


def test_bitcoin_e_nel_registro_dei_mercati_con_l_epic_del_conto_demo():
    btc = T.MARKETS["btc"]
    assert btc.epic == "CS.D.BITCOIN.CEBM.IP"
    assert btc.currency == "USD" and btc.display_div == 1.0

RISPOSTA_ORO_IG = {
    "instrument": {"name": "Gold", "valueOfOnePip": "0.1", "marginFactor": "5", "marginFactorUnit": "PERCENTAGE"},
    "dealingRules": {"minDealSize": {"value": "0.5"}, "maxDealSize": {"value": "100.0"},
                     "minNormalStopOrLimitDistance": {"value": "3.0"}},
    "snapshot": {"bid": "3700.5", "offer": "3701.1", "marketStatus": "TRADEABLE"},
}


def test_ordine_oro_con_risposta_IG_in_stringhe_arriva_all_invio():
    """Percorso completo: IG manda i numeri come testo, l'ordine deve comunque partire."""
    from unittest.mock import Mock, patch
    from cfdbot.ig_client import load_config
    from cfdbot.ig_exec import IGExec
    env = {"IG_API_KEY": "k", "IG_USERNAME": "u", "IG_PASSWORD": "p", "IG_ENV": "demo"}
    client = IGExec(load_config(env), http=Mock())
    st = {}
    with patch.object(client, "_get", return_value=RISPOSTA_ORO_IG), \
            patch.object(client, "open_position", return_value="R1") as invio, \
            patch.object(client, "confirm", return_value={"dealStatus": "ACCEPTED", "dealId": "D1"}):
        outcome, text = T.execute(client, st, GOLD, _setup("SHORT"), 1.1, NOW)
    assert outcome == "aperta", text
    body = invio.call_args.args[0]
    assert body["direction"] == "SELL"
    assert body["size"] > 0
    assert isinstance(body["stopDistance"], float)
