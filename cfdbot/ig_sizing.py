"""Dimensionamento degli ordini sul conto demo IG: solo calcolo, nessuna chiamata di rete.

Regole scelte dal titolare:
- il bot usa al massimo 200 € di capitale di partenza;
- ogni nuovo segnale impegna il 25% del capitale ancora libero: 200 € più i risultati
  già chiusi, meno i margini delle posizioni aperte;
- ogni segnale apre un'operazione: più posizioni possono restare aperte insieme;
- l'uscita è sul server IG: stop e take profit, senza uscita a tempo.

Le taglie sono arrotondate per difetto al passo minimo IG. Se la taglia è sotto il minimo,
o lo stop è più vicino della distanza minima IG, il segnale viene saltato: non si arrotonda in alto.
Il margine per unità è: prezzo × valore di un punto × percentuale di margine, convertito in euro.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

POOL_START_EUR = 200.0
STAKE_FRACTION = 0.25


def pool_eur(closed_results_eur: list[float]) -> float:
    """Capitale del bot: partenza più i risultati chiusi. Non scende sotto zero."""
    return max(0.0, POOL_START_EUR + sum(closed_results_eur))


def free_eur(pool: float, open_margins_eur: list[float]) -> float:
    """Capitale ancora libero: pool meno i margini impegnati."""
    return max(0.0, pool - sum(open_margins_eur))


def stake_eur(free: float) -> float:
    """Margine da impegnare per il nuovo segnale: 25% del capitale libero."""
    return max(0.0, free) * STAKE_FRACTION


@dataclass(frozen=True)
class Plan:
    ok: bool
    reason: str
    size: float = 0.0
    margin_eur: float = 0.0


def plan_order(*, free: float, price: float, stop_distance: float, margin_factor_pct: float,
               min_deal_size: float, min_stop_distance: float, value_per_pip: float = 1.0,
               eur_per_unit: float = 1.0) -> Plan:
    """Taglia per un ordine con margine pari al 25% del capitale libero.

    price e stop_distance sono nelle unità del mercato IG. eur_per_unit converte la valuta
    dello strumento in euro: 1/cambio EUR/USD per i mercati in dollari, 1 per quelli in euro.
    """
    if price <= 0 or margin_factor_pct <= 0 or min_deal_size <= 0 or value_per_pip <= 0 or eur_per_unit <= 0:
        return Plan(False, "dati di mercato non validi")
    if stop_distance < min_stop_distance:
        return Plan(False, f"stop sotto la distanza minima IG ({min_stop_distance})")
    margin_per_unit = price * value_per_pip * (margin_factor_pct / 100) * eur_per_unit
    budget = stake_eur(free)
    steps = math.floor(budget / (margin_per_unit * min_deal_size) + 1e-9)
    if steps < 1:
        needed = margin_per_unit * min_deal_size
        return Plan(False, f"taglia minima IG ({min_deal_size}) richiede circa {needed:.0f} €, "
                           f"budget {budget:.0f} €")
    size = round(steps * min_deal_size, 6)
    return Plan(True, "ok", size=size, margin_eur=round(size * margin_per_unit, 2))
