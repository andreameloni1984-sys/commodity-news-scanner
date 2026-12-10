"""Dimensionamento IG: capitale da 200 €, 25% per operazione, una posizione alla volta."""
import pytest

from cfdbot import ig_sizing as S


def test_pool_starts_at_200_and_follows_results():
    assert S.pool_eur([]) == 200.0
    assert S.pool_eur([30.0, -10.0]) == 220.0
    assert S.pool_eur([-250.0]) == 0.0


def test_stake_is_25_percent_of_pool():
    assert S.stake_eur(200.0) == 50.0
    assert S.stake_eur(220.0) == 55.0


def test_gold_example_rounds_down_to_minimum_step():
    # 50 € di margine, 5%, cambio 1,10 $/€ -> nominale 1.100 $ -> 0,296 oz -> passo 0,1 -> 0,2
    plan = S.plan_order(pool=200.0, open_positions=0, price=3717.0, stop_distance=33.89,
                        margin_factor_pct=5.0, min_deal_size=0.1, min_stop_distance=1.0, eur_usd=1.10)
    assert plan.ok
    assert plan.size == pytest.approx(0.2)
    assert plan.margin_eur <= S.stake_eur(200.0)


def test_never_rounds_up_to_reach_minimum():
    # taglia grezza 0,5 con minimo 1,0: si salta, non si porta a 1,0
    # 50 € = 55 $, margine 10% -> 550 $ nominali; a 1.100 il grezzo è 0,5
    plan = S.plan_order(pool=200.0, open_positions=0, price=1100.0, stop_distance=5.0,
                        margin_factor_pct=10.0, min_deal_size=1.0, min_stop_distance=1.0, eur_usd=1.10)
    assert not plan.ok and "sotto il minimo" in plan.reason


def test_stop_closer_than_ig_minimum_is_skipped():
    plan = S.plan_order(pool=200.0, open_positions=0, price=3717.0, stop_distance=0.5,
                        margin_factor_pct=5.0, min_deal_size=0.1, min_stop_distance=1.0, eur_usd=1.10)
    assert not plan.ok and "distanza minima" in plan.reason


def test_one_position_at_a_time():
    plan = S.plan_order(pool=200.0, open_positions=1, price=3717.0, stop_distance=33.89,
                        margin_factor_pct=5.0, min_deal_size=0.1, min_stop_distance=1.0, eur_usd=1.10)
    assert not plan.ok and plan.reason == "posizione già aperta"


def test_size_shrinks_when_pool_shrinks():
    big = S.plan_order(pool=400.0, open_positions=0, price=3717.0, stop_distance=33.89,
                       margin_factor_pct=5.0, min_deal_size=0.1, min_stop_distance=1.0, eur_usd=1.10)
    small = S.plan_order(pool=100.0, open_positions=0, price=3717.0, stop_distance=33.89,
                         margin_factor_pct=5.0, min_deal_size=0.1, min_stop_distance=1.0, eur_usd=1.10)
    assert big.size > small.size
