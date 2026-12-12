"""Dimensionamento IG: capitale da 200 €, 25% del capitale libero per ogni segnale."""
import pytest

from cfdbot import ig_sizing as S


def test_pool_starts_at_200_and_follows_results():
    assert S.pool_eur([]) == 200.0
    assert S.pool_eur([30.0, -10.0]) == 220.0
    assert S.pool_eur([-250.0]) == 0.0


def test_free_capital_excludes_open_margins():
    assert S.free_eur(200.0, [47.5, 10.0]) == pytest.approx(142.5)
    assert S.free_eur(50.0, [80.0]) == 0.0


def test_stake_is_25_percent_of_free_capital():
    assert S.stake_eur(200.0) == 50.0
    assert S.stake_eur(120.0) == 30.0


def test_gold_rounds_down_to_minimum_step():
    # budget 50 €, 5%, cambio 1,10 $/€: margine per oncia = 3717 × 5% / 1,10 = 169 € -> 0,29 oz -> 0,2
    plan = S.plan_order(free=200.0, price=3717.0, stop_distance=33.89, margin_factor_pct=5.0,
                        min_deal_size=0.1, min_stop_distance=1.0, eur_per_unit=1 / 1.10)
    assert plan.ok
    assert plan.size == pytest.approx(0.2)
    assert plan.margin_eur <= S.stake_eur(200.0)


def test_never_rounds_up_to_reach_minimum():
    plan = S.plan_order(free=200.0, price=1100.0, stop_distance=5.0, margin_factor_pct=10.0,
                        min_deal_size=1.0, min_stop_distance=1.0, eur_per_unit=1 / 1.10)
    assert not plan.ok and "richiede" in plan.reason


def test_stop_closer_than_ig_minimum_is_skipped():
    plan = S.plan_order(free=200.0, price=3717.0, stop_distance=0.5, margin_factor_pct=5.0,
                        min_deal_size=0.1, min_stop_distance=1.0, eur_per_unit=1 / 1.10)
    assert not plan.ok and "distanza minima" in plan.reason


def test_value_per_point_scales_the_margin():
    # Brent con valore del punto 10: a parità di budget la taglia è dieci volte più piccola
    base = S.plan_order(free=200.0, price=900.0, stop_distance=20.0, margin_factor_pct=10.0,
                        min_deal_size=0.01, min_stop_distance=1.0, value_per_pip=1.0, eur_per_unit=1 / 1.10)
    tenfold = S.plan_order(free=200.0, price=900.0, stop_distance=20.0, margin_factor_pct=10.0,
                           min_deal_size=0.01, min_stop_distance=1.0, value_per_pip=10.0,
                           eur_per_unit=1 / 1.10)
    assert base.size == pytest.approx(10 * tenfold.size, rel=0.02)


def test_several_positions_share_the_free_capital():
    first = S.plan_order(free=S.free_eur(200.0, []), price=3717.0, stop_distance=33.89,
                         margin_factor_pct=5.0, min_deal_size=0.1, min_stop_distance=1.0,
                         eur_per_unit=1 / 1.10)
    free_after = S.free_eur(200.0, [first.margin_eur])
    second = S.plan_order(free=free_after, price=3717.0, stop_distance=33.89,
                          margin_factor_pct=5.0, min_deal_size=0.1, min_stop_distance=1.0,
                          eur_per_unit=1 / 1.10)
    assert first.ok and second.ok
    assert second.size <= first.size


def test_size_shrinks_when_free_capital_shrinks():
    big = S.plan_order(free=400.0, price=3717.0, stop_distance=33.89, margin_factor_pct=5.0,
                       min_deal_size=0.1, min_stop_distance=1.0, eur_per_unit=1 / 1.10)
    small = S.plan_order(free=100.0, price=3717.0, stop_distance=33.89, margin_factor_pct=5.0,
                         min_deal_size=0.1, min_stop_distance=1.0, eur_per_unit=1 / 1.10)
    assert big.size > small.size


def test_bitcoin_da_0_10_usd_entra_nei_50_euro_e_quello_da_1_usd_no():
    # Prezzo e dati del dettaglio IG letti il 12 dicembre: margine 50%, taglia minima 0,01.
    common = dict(free=200.0, price=47473.0, stop_distance=1500.0, margin_factor_pct=50.0,
                  min_deal_size=0.01, min_stop_distance=1.0, eur_per_unit=1 / 1.08)
    piccolo = S.plan_order(value_per_pip=0.10, **common)
    grande = S.plan_order(value_per_pip=1.00, **common)
    assert piccolo.ok and piccolo.size == pytest.approx(0.02)
    assert piccolo.margin_eur <= S.stake_eur(200.0)
    assert not grande.ok and "richiede" in grande.reason
