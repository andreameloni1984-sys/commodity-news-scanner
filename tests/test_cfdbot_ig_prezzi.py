"""Prezzi recenti del bot paper letti da IG: cambia solo last_price, con fallback su Yahoo."""
from datetime import datetime, timezone

from cfdbot import ig_prezzi
from cfdbot.data import Bars
from cfdbot.ig_client import IGAPIError

ORA = datetime(2026, 12, 14, 9, 30, tzinfo=timezone.utc)


def bars(simbolo):
    t = [datetime(2026, 12, 11, tzinfo=timezone.utc)]
    return Bars(simbolo, t, [100.0], [101.0], [99.0], [100.5], last_price=100.5,
                last_price_time=datetime(2026, 12, 11, tzinfo=timezone.utc), source="yahoo")


def fetcher_finto(symbol, *args, **kwargs):
    return bars(symbol)


class ClienteFinto:
    def __init__(self, dettagli=None, errore=None):
        self.dettagli = dettagli or {}
        self.errore = errore
        self.epic_letti = []

    def market_details(self, epic):
        self.epic_letti.append(epic)
        if self.errore:
            raise self.errore
        return self.dettagli


APERTO = {"market_status": "TRADEABLE", "bid": 3700.0, "offer": 3701.0}


def test_il_prezzo_recente_viene_da_ig_e_il_resto_delle_barre_non_cambia():
    cliente = ClienteFinto(APERTO)
    out = ig_prezzi.con_ig(fetcher_finto, cliente, lambda: ORA)("GC=F", range_="2y")
    assert out.last_price == 3700.5 and out.last_price_time == ORA
    assert out.close == [100.5] and out.high == [101.0] and out.low == [99.0]
    assert cliente.epic_letti == ["CS.D.CFEGOLD.CEB.IP"]


def test_petrolio_e_brent_sono_quotati_in_centesimi_su_ig():
    cliente = ClienteFinto({"market_status": "TRADEABLE", "bid": 7785.0, "offer": 7787.0})
    out = ig_prezzi.con_ig(fetcher_finto, cliente, lambda: ORA)("CL=F", range_="2y")
    assert abs(out.last_price - 77.86) < 1e-9


def test_un_simbolo_fuori_mappa_resta_come_e_e_non_chiama_ig():
    cliente = ClienteFinto(APERTO)
    out = ig_prezzi.con_ig(fetcher_finto, cliente, lambda: ORA)("EURUSD=X", range_="5d")
    assert out.last_price == 100.5 and cliente.epic_letti == []


def test_mercato_non_negoziabile_lascia_il_prezzo_di_yahoo():
    cliente = ClienteFinto({"market_status": "EDITS_ONLY", "bid": 3700.0, "offer": 3701.0})
    out = ig_prezzi.con_ig(fetcher_finto, cliente, lambda: ORA)("GC=F", range_="2y")
    assert out.last_price == 100.5


def test_quote_mancanti_lasciano_il_prezzo_di_yahoo():
    cliente = ClienteFinto({"market_status": "TRADEABLE", "bid": None, "offer": None})
    out = ig_prezzi.con_ig(fetcher_finto, cliente, lambda: ORA)("GC=F", range_="2y")
    assert out.last_price == 100.5


def test_un_errore_di_ig_non_interrompe_il_bot():
    cliente = ClienteFinto(errore=IGAPIError("HTTP 403"))
    out = ig_prezzi.con_ig(fetcher_finto, cliente, lambda: ORA)("^NDX", range_="2y")
    assert out.last_price == 100.5


def test_senza_trading_ig_il_fetcher_resta_quello_di_yahoo():
    assert ig_prezzi.fetcher_per_il_bot(fetcher_finto, env={}) is fetcher_finto
    assert ig_prezzi.fetcher_per_il_bot(fetcher_finto, env={"IG_TRADING": "off"}) is fetcher_finto


def test_l_epic_e_il_divisore_coincidono_con_i_mercati_del_bot_ig():
    from cfdbot import ig_trade
    per_epic = {m.epic: m for m in ig_trade.MARKETS.values()}
    for simbolo, (epic, divisore) in ig_prezzi.MAPPA.items():
        if epic in per_epic:
            assert per_epic[epic].display_div == divisore, simbolo
