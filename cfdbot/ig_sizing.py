"""Dimensionamento degli ordini sul conto demo IG: solo calcolo, nessuna chiamata di rete.

Regole scelte dal titolare:
- il bot usa al massimo 200 € di capitale di partenza;
- ogni operazione impegna il 25% del capitale del bot, cioè 200 € più i risultati
  già chiusi (se il bot perde, il 25% si riduce);
- il 25% è il margine impegnato: con il valore nominale da 50 € l'oro non si
  potrebbe aprire, perché la taglia minima (0,1) vale circa 370 $;
- una posizione alla volta: quattro operazioni da 25% occuperebbero tutto il capitale.

Le taglie sono arrotondate per difetto al passo minimo IG. Se la taglia è sotto il
minimo, o lo stop è più vicino della distanza minima IG, il segnale viene saltato
e non si arrotonda in alto.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

POOL_START_EUR = 200.0
STAKE_FRACTION = 0.25
MAX_OPEN_POSITIONS = 1


def pool_eur(closed_results_eur: list[float]) -> float:
    """Capitale del bot: partenza più i risultati chiusi. Non scende sotto zero."""
    return max(0.0, POOL_START_EUR + sum(closed_results_eur))


def stake_eur(pool: float) -> float:
    """Margine da impegnare per un'operazione: 25% del capitale del bot."""
    return max(0.0, pool) * STAKE_FRACTION


@dataclass(frozen=True)
class Plan:
    ok: bool
    reason: str
    size: float = 0.0
    margin_eur: float = 0.0


def plan_order(*, pool: float, open_positions: int, price: float, stop_distance: float,
               margin_factor_pct: float, min_deal_size: float, min_stop_distance: float,
               eur_usd: float) -> Plan:
    """Taglia per un ordine con margine pari al 25% del capitale del bot.

    price e stop_distance sono nelle stesse unità del mercato IG (per i CFD da 1 $ a punto,
    la taglia è il numero di unità). eur_usd è il cambio: dollari per un euro.
    """
    if open_positions >= MAX_OPEN_POSITIONS:
        return Plan(False, "posizione già aperta")
    if price <= 0 or margin_factor_pct <= 0 or min_deal_size <= 0 or eur_usd <= 0:
        return Plan(False, "dati di mercato non validi")
    if stop_distance < min_stop_distance:
        return Plan(False, f"stop sotto la distanza minima IG ({min_stop_distance})")
    margin_usd = stake_eur(pool) * eur_usd
    notional_usd = margin_usd / (margin_factor_pct / 100)
    raw_size = notional_usd / price
    # arrotondamento per difetto al passo minimo IG: mai in alto
    size = math.floor(raw_size / min_deal_size + 1e-9) * min_deal_size
    size = round(size, 6)
    if size < min_deal_size:
        return Plan(False, f"taglia sotto il minimo IG ({min_deal_size})")
    margin_used_eur = size * price * (margin_factor_pct / 100) / eur_usd
    return Plan(True, "ok", size=size, margin_eur=round(margin_used_eur, 2))
