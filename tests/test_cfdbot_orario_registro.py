"""Registro orario di oro e Nasdaq in sola registrazione: niente ordini, spread letto da IG."""
import inspect
from datetime import datetime, timedelta, timezone

from cfdbot import orario_registro as O, strategy
from cfdbot.data import Bars

EPIC = O.MARKETS[0][1]
INIZIO = datetime(2026, 6, 1, tzinfo=timezone.utc)
SPREAD = 0.9


def serie(n):
    """Trend rialzista dolce su barre orarie: nessun breakout né pullback prima dell'ultima barra."""
    closes = [100.0 + 0.1 * k for k in range(n)]
    times = [INIZIO + timedelta(hours=k) for k in range(n)]
    bars = Bars(EPIC, times, list(closes), [c + 0.5 for c in closes], [c - 0.5 for c in closes],
                list(closes), source="ig")
    return bars, [SPREAD] * n


def aggiungi(bars, spreads, apertura, massimo, minimo, chiusura, spread=SPREAD):
    nuova = bars.time[-1] + timedelta(hours=1)
    nuovi = Bars(EPIC, bars.time + [nuova], bars.open + [apertura], bars.high + [massimo],
                 bars.low + [minimo], bars.close + [chiusura], source="ig")
    return nuovi, spreads + [spread]


def segnale_long():
    """220 barre di trend, poi l'ultima chiude sopra il massimo delle 20 precedenti: breakout LONG."""
    bars, spreads = serie(220)
    c = bars.close[-1]
    return aggiungi(bars, spreads, c, c + 3.5, c - 0.5, c + 3.0)


def primo_segnale(bars, spreads, inizio=INIZIO):
    rows = O._segnali("Oro", EPIC, bars, spreads, inizio)
    assert rows
    return rows[0]


def test_il_segnale_dell_ultima_barra_aspetta_l_apertura_successiva():
    bars, spreads = segnale_long()
    rows = O._segnali("Oro", EPIC, bars, spreads, INIZIO)
    assert len(rows) == 1
    assert rows[0]["direzione"] == "LONG" and rows[0]["tipo_segnale"] == "breakout"
    assert rows[0]["stato"] == "in attesa dell'apertura successiva"


def test_il_target_usa_lo_spread_letto_da_ig_e_registra_le_ore():
    bars, spreads = segnale_long()
    setup = strategy.evaluate(bars)
    entrata = bars.close[-1] + 0.2
    _, target = strategy.levels("LONG", entrata, setup.atr)
    bars, spreads = aggiungi(bars, spreads, entrata, entrata + 0.1, entrata - 0.1, entrata, spread=1.2)
    bars, spreads = aggiungi(bars, spreads, entrata, target + 0.2, entrata - 0.1, target, spread=0.8)
    row = primo_segnale(bars, spreads)
    assert row["stato"] == "chiuso" and row["esito"] == "target"
    assert row["ore_aperta"] == 2                       # ingresso alla barra di entrata, uscita alla successiva
    assert row["spread_ingresso"] == 1.2                # lo spread della barra di ingresso, non quello medio
    assert abs(row["R_lordo"] - strategy.TARGET_ATR / strategy.STOP_ATR) < 0.002
    risk = entrata - strategy.levels("LONG", entrata, setup.atr)[0]
    assert abs(row["R_netto"] - round((strategy.TARGET_ATR * setup.atr - 1.2) / risk, 3)) < 0.002


def test_lo_stop_chiude_la_posizione_in_perdita_di_circa_un_r():
    bars, spreads = segnale_long()
    setup = strategy.evaluate(bars)
    entrata = bars.close[-1] + 0.2
    stop, _ = strategy.levels("LONG", entrata, setup.atr)
    bars, spreads = aggiungi(bars, spreads, entrata, entrata + 0.1, entrata - 0.1, entrata)
    bars, spreads = aggiungi(bars, spreads, entrata, entrata + 0.1, stop - 0.5, stop)
    row = primo_segnale(bars, spreads)
    assert row["esito"] == "stop"
    assert abs(row["R_lordo"] + 1.0) < 0.002
    assert row["R_netto"] < row["R_lordo"]


def test_nella_stessa_barra_vince_lo_stop():
    bars, spreads = segnale_long()
    setup = strategy.evaluate(bars)
    entrata = bars.close[-1] + 0.2
    stop, target = strategy.levels("LONG", entrata, setup.atr)
    bars, spreads = aggiungi(bars, spreads, entrata, entrata + 0.1, entrata - 0.1, entrata)
    bars, spreads = aggiungi(bars, spreads, entrata, target + 0.5, stop - 0.5, entrata)
    assert primo_segnale(bars, spreads)["esito"] == "stop"


def test_i_segnali_prima_della_partenza_non_si_registrano():
    bars, spreads = segnale_long()
    ultima = bars.time[-1]
    assert O._segnali("Oro", EPIC, bars, spreads, ultima + timedelta(hours=1)) == []
    assert len(O._segnali("Oro", EPIC, bars, spreads, ultima)) == 1


def test_il_registro_orario_non_puo_aprire_ordini_ne_inviare_messaggi():
    assert not hasattr(O, "open_position") and not hasattr(O, "confirm")
    fonte = inspect.getsource(O)
    assert "open_position" not in fonte and "notify" not in fonte and "emit" not in fonte


class ClienteFinto:
    """Registra le richieste orarie; restituisce prezzi fissi e un residuo di allowance."""

    def __init__(self, allowance, prezzi=()):
        self.allowance = allowance
        self.prezzi = list(prezzi)
        self.richieste = []

    def hourly_prices(self, epic, num_points):
        self.richieste.append((epic, num_points))
        return self.prezzi, self.allowance


def test_la_sonda_non_si_ripete_ad_ogni_giro_del_bot():
    st: dict = {}
    cliente = ClienteFinto(allowance=1155)
    base = datetime(2026, 12, 14, tzinfo=timezone.utc)
    O.run_pass(base, st, cliente)
    O.run_pass(base + timedelta(minutes=15), st, cliente)
    O.run_pass(base + timedelta(hours=13), st, cliente)
    assert cliente.richieste == [(EPIC, 1), (EPIC, 1)]
    assert st["orario"]["registro"] == []


def riga_ig(quando: datetime, bid: float, ask: float) -> dict:
    """Candela nel formato IG: bid e ask per apertura, massimo, minimo e chiusura."""
    q = {"bid": bid, "ask": ask}
    return {"snapshotTimeUTC": quando.replace(tzinfo=None).isoformat(), "openPrice": q,
            "highPrice": q, "lowPrice": q, "closePrice": q}


def test_il_refresh_legge_lo_spread_dai_prezzi_bid_ask_di_ig():
    bars, spreads = serie(220)
    ultima = bars.time[-1]
    entry = {"fetched": (ultima - timedelta(hours=3)).isoformat(),
             "time": [t.isoformat() for t in bars.time], "open": bars.open, "high": bars.high,
             "low": bars.low, "close": bars.close, "spread": spreads}
    st = {"orario": {"inizio": INIZIO.isoformat(), "bars": {EPIC: entry}, "ultima_sonda": None,
                     "ultima_valutazione": {}, "registro": []}}
    nuovo = ultima + timedelta(hours=1)
    cliente = ClienteFinto(allowance=5000, prezzi=[riga_ig(nuovo, 99.0, 99.8)])
    now = nuovo + timedelta(minutes=30)
    O.run_pass(now, st, cliente)
    cache = st["orario"]["bars"][EPIC]
    assert cache["time"][-1] == nuovo.isoformat()
    assert abs(cache["spread"][-1] - 0.8) < 1e-9
    assert (EPIC, O.BARS_REFRESH) in cliente.richieste


def test_la_barra_in_corso_non_viene_valutata():
    bars, spreads = serie(220)
    ultima = bars.time[-1]
    entry = {"fetched": ultima.isoformat(), "time": [t.isoformat() for t in bars.time],
             "open": bars.open, "high": bars.high, "low": bars.low, "close": bars.close, "spread": spreads}
    st = {"orario": {"inizio": INIZIO.isoformat(), "bars": {EPIC: entry}, "ultima_sonda": None,
                     "ultima_valutazione": {}, "registro": []}}
    cliente = ClienteFinto(allowance=5000)
    # 30 minuti dopo l'ultima barra: l'ultima barra è ancora in corso e non si valuta.
    O.run_pass(ultima + timedelta(minutes=30), st, cliente)
    valutazioni = [r for r in st["orario"]["registro"] if r["tipo"] == "valutazione" and r["epic"] == EPIC]
    assert len(valutazioni) == 1
    assert valutazioni[0]["barra"] == bars.time[-2].isoformat()
