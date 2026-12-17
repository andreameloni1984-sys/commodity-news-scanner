from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from intraday515 import indicators as ind
from intraday515 import news, risk
from intraday515.backtest import apply_portfolio_rules, SimTrade, simulate_instrument, stats
from intraday515.config import RiskParams, Settings, StrategyParams, load_overrides
from intraday515.data import Candles
from intraday515.scanner import select
from intraday515.strategy import build_15m, build_5m, evaluate_at, levels

P = StrategyParams()
T0 = datetime(2026, 12, 15, 13, 0, tzinfo=timezone.utc)


def _candles(closes, interval="5m", step=300, spread=0.5, vol=100.0, start=T0):
    n = len(closes)
    opens = [closes[0]] + closes[:-1]
    return Candles("TEST", interval, [start + timedelta(seconds=step * i) for i in range(n)], opens,
                   [max(o, c) + spread for o, c in zip(opens, closes)],
                   [min(o, c) - spread for o, c in zip(opens, closes)], list(closes), [vol] * n)


# --- matematica di stop e target: l'esempio del documento ---------------------------------

def test_levels_long_example_from_spec():
    e, s, tp1, tp2 = levels(2650.0, 5.0, 1, P)
    assert s == pytest.approx(2644.0)
    assert tp1 == pytest.approx(2659.0)
    assert tp2 == pytest.approx(2662.0)


def test_levels_short_mirror():
    e, s, tp1, tp2 = levels(2650.0, 5.0, -1, P)
    assert (s, tp1, tp2) == pytest.approx((2656.0, 2641.0, 2638.0))


def test_structural_stop_goes_beyond_swing_low_only_when_farther():
    _, s, tp1, _ = levels(100.0, 1.0, 1, P, structural=98.0)
    assert s == pytest.approx(98.0 - 0.1)          # oltre il minimo strutturale
    assert tp1 == pytest.approx(100.0 + 1.5 * 2.1)
    _, s2, _, _ = levels(100.0, 1.0, 1, P, structural=99.5)
    assert s2 == pytest.approx(98.8)                # lo stop ATR è già più lontano


# --- indicatori -----------------------------------------------------------------------------

def test_ema_seed_and_alignment():
    out = ind.ema([1, 2, 3, 4, 5], 3)
    assert out[:2] == [None, None]
    assert out[2] == pytest.approx(2.0)
    assert out[4] == pytest.approx(4.0)


def test_rsi_extremes():
    assert ind.rsi(list(range(1, 30)), 14)[-1] == 100.0
    assert ind.rsi(list(range(30, 1, -1)), 14)[-1] == pytest.approx(0.0)


def test_atr_constant_range():
    c = [10.0] * 40
    assert ind.atr([11.0] * 40, [9.0] * 40, c, 14)[-1] == pytest.approx(2.0)


def test_vwap_resets_each_session_and_time_weighting():
    t1 = datetime(2026, 12, 15, 21, 0, tzinfo=timezone.utc)   # 16:00 NY
    t2 = datetime(2026, 12, 15, 23, 30, tzinfo=timezone.utc)  # 18:30 NY: nuova sessione CME
    v = ind.vwap([t1, t2], [10, 20], [10, 20], [10, 20], [5, 5], "cme")
    assert v == [10, 20]
    v2 = ind.vwap([t1, t1], [10, 20], [10, 20], [10, 20], [0, 0], "cme", use_volume=False)
    assert v2[-1] == pytest.approx(15)


# --- regole di ingresso --------------------------------------------------------------------

def _uptrend_with_pullback():
    closes = [100 + 0.3 * i for i in range(300)]
    # ritracciamento verso le medie e candela rialzista di conferma
    closes += [closes[-1] - 0.4, closes[-1] - 0.8, closes[-1] - 1.0, closes[-1] - 0.9, closes[-1] - 0.2]
    return closes


def test_long_setup_rules_and_levels():
    settings = Settings()
    inst = replace(settings.instrument("xauusd"), spread=0.01, min_atr_pct=0.0)
    c5 = _candles(_uptrend_with_pullback())
    c15 = _candles([100 + 0.9 * i for i in range(120)], "15m", 900, start=T0 - timedelta(minutes=15 * 20))
    p = replace(P, rsi_long=(0, 100))
    f5, t15 = build_5m(c5, inst, p), build_15m(c15, p)
    s = evaluate_at(inst, f5, t15, len(c5) - 1, len(c15) - 1, p)
    assert s.direction == "LONG"
    assert s.conditions["trend_15m"] and s.conditions["ema_5m"] and s.conditions["candela_conferma"]
    assert s.conditions["ritracciamento"]
    assert s.entry > c5.high[-1]
    assert s.stop < min(c5.low[-6:])
    assert s.tp2 > s.tp1 > s.entry
    assert 0 <= s.score <= 100


def test_rsi_out_of_band_blocks_signal():
    settings = Settings()
    inst = replace(settings.instrument("xauusd"), spread=0.01, min_atr_pct=0.0)
    c5 = _candles(_uptrend_with_pullback())
    c15 = _candles([100 + 0.9 * i for i in range(120)], "15m", 900, start=T0 - timedelta(minutes=15 * 20))
    p = replace(P, rsi_long=(99, 100))
    s = evaluate_at(inst, build_5m(c5, inst, p), build_15m(c15, p), len(c5) - 1, len(c15) - 1, p)
    assert not s.conditions["rsi"] and not s.is_signal


def test_excessive_cost_rejected():
    settings = Settings()
    inst = replace(settings.instrument("xauusd"), spread=50.0, min_atr_pct=0.0)
    c5 = _candles(_uptrend_with_pullback())
    c15 = _candles([100 + 0.9 * i for i in range(120)], "15m", 900, start=T0 - timedelta(minutes=15 * 20))
    s = evaluate_at(inst, build_5m(c5, inst, P), build_15m(c15, P), len(c5) - 1, len(c15) - 1, P)
    assert any("costi" in r for r in s.rejections)
    assert not s.is_signal


# --- capitale e limiti ---------------------------------------------------------------------

def test_position_size_formula():
    inst = replace(Settings().instrument("xauusd"), point_value=1.0, size_step=0.01)
    # 10.000 × 0,25% / (6 × 1) = 4,1666 → 4,16
    assert risk.position_size(10_000, 0.25, 6.0, inst) == pytest.approx(4.16)
    assert risk.position_size(10_000, 0.25, 6.0, replace(inst, point_value=None)) is None


def _state(results, open_keys=()):
    st = risk.DayState("2026-12-15")
    for k, r in results:
        st.trades.append(risk.Trade(k, "LONG", None, "x", r, r * 0.25))
    for k in open_keys:
        st.trades.append(risk.Trade(k, "LONG", "petrolio", "x"))
    return st


def test_daily_limits():
    rp = RiskParams()
    assert risk.can_open(_state([]), rp)[0]
    assert not risk.can_open(_state([("a", -1), ("b", -1)]), rp)[0]            # 2 perdite consecutive
    assert not risk.can_open(_state([("a", 1), ("b", -1), ("c", 2)]), rp)[0]  # 3 operazioni
    assert not risk.can_open(_state([], open_keys=["usoil"]), rp)[0]          # 1 posizione alla volta
    st = _state([("a", -1), ("b", 0.5), ("c", -1)])
    st.trades = st.trades[:1] + [risk.Trade("z", "LONG", None, "x", -2.0, -0.5)]
    assert not risk.can_open(st, rp)[0]                                       # -0,75%


def test_state_roundtrip(tmp_path):
    now = datetime(2026, 12, 15, 10, tzinfo=timezone.utc)
    st = risk.load(tmp_path / "s.json", now)
    st.trades.append(risk.Trade("xauusd", "LONG", None, now.isoformat()))
    risk.save(tmp_path / "s.json", st)
    assert len(risk.load(tmp_path / "s.json", now).trades) == 1
    assert risk.load(tmp_path / "s.json", now + timedelta(days=1)).trades == []   # nuovo giorno


class _S:
    def __init__(self, key, score, settings, direction="LONG"):
        self.instrument = settings.instrument(key)
        self.score, self.direction, self.rejections = score, direction, []
        self.is_signal = True


def test_select_keeps_one_per_correlated_group_and_max_three():
    st = Settings()
    setups = [_S("usoil", 80, st), _S("brent", 90, st), _S("nas100", 88, st), _S("spx500", 86, st),
              _S("xauusd", 77, st), _S("eurusd", 76, st)]
    chosen, _ = select(setups, risk.DayState("d"), st)
    keys = [s.instrument.key for s in chosen]
    assert keys == ["brent", "nas100", "xauusd"]
    assert any("correlato" in r for r in setups[0].rejections)


def test_select_respects_daily_stop():
    st = Settings()
    chosen, reason = select([_S("xauusd", 90, st)], _state([("a", -1), ("b", -1)]), st)
    assert chosen == [] and "perdite" in reason


# --- notizie -------------------------------------------------------------------------------

def test_news_block_window():
    ev = news.parse([{"date": "2026-12-15T08:30:00-05:00", "country": "USD", "title": "CPI m/m", "impact": "High"},
                     {"date": "2026-12-15T10:30:00-05:00", "country": "USD", "title": "Crude Oil Inventories", "impact": "Medium"}])
    st = Settings()
    at = datetime(2026, 12, 15, 13, 25, tzinfo=timezone.utc)
    assert news.blocking_event(st.instrument("xauusd"), at, ev)
    assert news.blocking_event(st.instrument("xauusd"), at + timedelta(hours=1), ev) is None
    oil_time = datetime(2026, 12, 15, 15, 35, tzinfo=timezone.utc)
    assert news.blocking_event(st.instrument("usoil"), oil_time, ev)
    assert news.blocking_event(st.instrument("eurusd"), oil_time, ev) is None


def test_load_overrides(tmp_path):
    f = tmp_path / "c.json"
    f.write_text('{"risk": {"capital": 5000}, "instruments": {"xauusd": {"point_value": 1}}, "enabled": ["xauusd"]}')
    s = load_overrides(f)
    assert s.risk.capital == 5000 and len(s.universe) == 1 and s.universe[0].point_value == 1
    f.write_text('{"risk": {"capitale": 1}}')
    with pytest.raises(KeyError):
        load_overrides(f)


# --- backtest ------------------------------------------------------------------------------

def test_backtest_runs_and_costs_reduce_result():
    st = Settings()
    inst = replace(st.instrument("xauusd"), spread=0.0, min_atr_pct=0.0)
    wave = []
    x = 100.0
    for i in range(1500):
        x += 0.25 if (i // 12) % 3 else -0.35
        wave.append(x)
    c5 = _candles(wave)
    c15 = _candles(wave[::3], "15m", 900)
    s_loose = Settings(strategy=replace(st.strategy, rsi_long=(0, 100), rsi_short=(0, 100), score_valid=0,
                                                       max_risk_atr=20))
    free = simulate_instrument(inst, c15, c5, s_loose)
    costly = simulate_instrument(replace(inst, spread=0.05), c15, c5, s_loose)
    assert free, "nessuna operazione simulata"
    assert sum(t.r for t in costly) < sum(t.gross_r for t in costly) + 1e-9
    assert all(t.exit_time > t.fill_time for t in free)


def test_portfolio_rules_one_position_and_daily_caps():
    st = Settings()
    t = lambda m, r, dur=10: SimTrade("k", "f", None, "LONG", 80, T0 + timedelta(minutes=m),
                                      T0 + timedelta(minutes=m + dur), r, r, "x")
    taken = apply_portfolio_rules([t(0, -1), t(5, 1), t(20, -1), t(40, 1)], st)
    assert [x.fill_time.minute for x in taken] == [0, 20]   # sovrapposta saltata; stop dopo 2 perdite
    s = stats(taken)
    assert s["operazioni"] == 2 and s["totale_R"] == -2
