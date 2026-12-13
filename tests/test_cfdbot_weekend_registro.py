"""Registro dei segnali weekend IG in sola registrazione: niente ordini, esiti come nel backtest."""
import inspect
import json
from datetime import date, datetime, timedelta, timezone

from cfdbot import backtest, ig_registro, strategy, weekend_registro as W
from cfdbot.data import Bars

EPIC = "IX.D.SUNGOLD.CEB.IP"
SPREAD = 6.0
PRIMO_GIORNO = date(2026, 6, 1)


def serie(n: int) -> Bars:
    """Trend rialzista dolce: nessun breakout né pullback prima dell'ultima barra."""
    closes = [100.0 + 0.1 * k for k in range(n)]
    times = [datetime(2026, 6, 1, tzinfo=timezone.utc) + timedelta(days=k) for k in range(n)]
    return Bars(EPIC, times, list(closes), [c + 0.5 for c in closes], [c - 0.5 for c in closes],
                list(closes), source="ig")


def aggiungi(bars: Bars, apertura: float, massimo: float, minimo: float, chiusura: float) -> Bars:
    nuova = bars.time[-1] + timedelta(days=1)
    return Bars(EPIC, bars.time + [nuova], bars.open + [apertura], bars.high + [massimo],
                bars.low + [minimo], bars.close + [chiusura], source="ig")


def segnale_long() -> Bars:
    """220 barre di trend, poi l'ultima chiude sopra il massimo a 20 giorni: breakout LONG."""
    base = serie(220)
    c = base.close[-1]
    return aggiungi(base, c, c + 3.5, c - 0.5, c + 3.0)


def primo_segnale(bars: Bars, inizio: date = PRIMO_GIORNO) -> dict:
    """Il primo segnale della serie: quello di cui si verifica l'esito. Gli altri (es. un breakout
    sulla barra di ingresso) sono segnali separati, come per il bot che ammette più posizioni."""
    rows = W._segnali("Oro weekend", EPIC, SPREAD, bars, inizio)
    assert rows
    return rows[0]


def test_il_segnale_dell_ultima_barra_aspetta_l_apertura_successiva():
    rows = W._segnali("Oro weekend", EPIC, SPREAD, segnale_long(), PRIMO_GIORNO)
    assert len(rows) == 1
    row = rows[0]
    assert row["direzione"] == "LONG" and row["tipo_segnale"] == "breakout"
    assert row["stato"] == "in attesa dell'apertura successiva"
    assert row["esito"] is None and row["R_netto"] is None


def test_il_target_si_chiude_con_r_lordo_di_2_su_1_5_e_costi_del_backtest():
    bars = segnale_long()
    setup = strategy.evaluate(bars)
    entrata = bars.close[-1] + 0.2
    _, target = strategy.levels("LONG", entrata, setup.atr)
    bars = aggiungi(bars, entrata, entrata + 0.1, entrata - 0.1, entrata)        # barra di ingresso
    bars = aggiungi(bars, entrata, target + 0.2, entrata - 0.1, target)          # tocca il target
    row = primo_segnale(bars)
    assert row["stato"] == "chiuso" and row["esito"] == "target"
    assert abs(row["R_lordo"] - strategy.TARGET_ATR / strategy.STOP_ATR) < 0.002
    costo = SPREAD + backtest.OVERNIGHT * entrata * 1      # una notte di finanziamento
    risk = entrata - strategy.levels("LONG", entrata, setup.atr)[0]
    assert abs(row["R_netto"] - round((strategy.TARGET_ATR * setup.atr - costo) / risk, 3)) < 0.002


def test_lo_stop_chiude_la_posizione_in_perdita_di_circa_un_r():
    bars = segnale_long()
    setup = strategy.evaluate(bars)
    entrata = bars.close[-1] + 0.2
    stop, _ = strategy.levels("LONG", entrata, setup.atr)
    bars = aggiungi(bars, entrata, entrata + 0.1, entrata - 0.1, entrata)
    bars = aggiungi(bars, entrata, entrata + 0.1, stop - 0.5, stop)              # scende sotto lo stop
    row = primo_segnale(bars)
    assert row["esito"] == "stop"
    assert abs(row["R_lordo"] + 1.0) < 0.002
    assert row["R_netto"] < row["R_lordo"]


def test_nella_stessa_barra_vince_lo_stop_come_nel_backtest():
    bars = segnale_long()
    setup = strategy.evaluate(bars)
    entrata = bars.close[-1] + 0.2
    stop, target = strategy.levels("LONG", entrata, setup.atr)
    bars = aggiungi(bars, entrata, entrata + 0.1, entrata - 0.1, entrata)
    bars = aggiungi(bars, entrata, target + 0.5, stop - 0.5, entrata)           # tocca stop e target
    assert primo_segnale(bars)["esito"] == "stop"


def test_i_segnali_prima_della_partenza_non_si_registrano():
    bars = segnale_long()
    ultimo = bars.time[-1].date()
    assert W._segnali("Oro weekend", EPIC, SPREAD, bars, ultimo + timedelta(days=1)) == []
    assert len(W._segnali("Oro weekend", EPIC, SPREAD, bars, ultimo)) == 1


def test_il_registro_non_puo_aprire_ordini_ne_inviare_messaggi():
    assert not hasattr(W, "open_position") and not hasattr(W, "confirm")
    fonte = inspect.getsource(W)
    assert "open_position" not in fonte and "notify" not in fonte and "emit" not in fonte


class ClienteFinto:
    """Registra le richieste e restituisce un residuo fisso di allowance, senza prezzi."""

    def __init__(self, allowance: int):
        self.allowance = allowance
        self.richieste: list[tuple[str, int]] = []

    def daily_prices(self, epic, num_points):
        self.richieste.append((epic, num_points))
        return [], self.allowance


def test_primo_caricamento_rimandato_se_l_allowance_non_basta():
    st: dict = {}
    cliente = ClienteFinto(allowance=1155)
    W.run_pass(datetime(2026, 12, 14, tzinfo=timezone.utc), st, cliente)
    assert cliente.richieste == [(W.WEEKEND[0][1], 1)]          # solo la sonda da 1 punto
    assert st["weekend"]["registro"] == []
    assert st["weekend"]["bars"] == {}


def test_la_sonda_non_si_ripete_ad_ogni_giro_del_bot():
    st: dict = {}
    cliente = ClienteFinto(allowance=1155)
    base = datetime(2026, 12, 14, tzinfo=timezone.utc)
    W.run_pass(base, st, cliente)
    W.run_pass(base + timedelta(minutes=15), st, cliente)     # un quarto d'ora dopo: niente sonda
    W.run_pass(base + timedelta(hours=13), st, cliente)       # dopo 12 ore: di nuovo la sonda
    assert cliente.richieste == [(W.WEEKEND[0][1], 1), (W.WEEKEND[0][1], 1)]


def test_con_allowance_sufficiente_il_primo_caricamento_parte_ma_senza_barre_non_registra_nulla():
    st: dict = {}
    cliente = ClienteFinto(allowance=9000)
    W.run_pass(datetime(2026, 12, 14, tzinfo=timezone.utc), st, cliente)
    assert cliente.richieste[0] == (W.WEEKEND[0][1], 1)
    assert [n for _, n in cliente.richieste[1:]] == [W.BARS_FULL] * len(W.WEEKEND)
    assert st["weekend"]["registro"] == []


def test_l_esportazione_include_il_registro_weekend(tmp_path):
    riga = {"tipo": "segnale", "epic": EPIC, "barra_segnale": "2026-12-12", "stato": "aperto"}
    state = {"weekend": {"registro": [riga]}}
    path = tmp_path / "cfd_state.json"
    path.write_text(json.dumps(state), encoding="utf-8")
    righe = [json.loads(r) for r in ig_registro.export_lines(path)]
    assert righe == [riga]
