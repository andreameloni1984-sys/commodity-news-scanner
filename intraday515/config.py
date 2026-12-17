"""INTRADAY 5–15: universo, parametri e limiti di rischio.

Tutti i valori sono modificabili da un file JSON (vedi load_overrides) senza toccare il codice.
I costi (spread, commissioni) e il valore del punto sono STIME: vanno sostituiti con quelli
effettivi del broker usato, altrimenti filtro costi e quantità sono solo indicativi.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from pathlib import Path


@dataclass(frozen=True)
class Instrument:
    key: str
    name: str
    family: str              # commodity | index | forex | crypto
    yahoo: str               # simbolo dati Yahoo (futures/indice/spot come proxy del CFD)
    spread: float            # spread tipico in punti di prezzo
    commission: float = 0.0  # commissione andata+ritorno, in punti di prezzo
    point_value: float | None = None  # valore di 1 punto per 1 unità/lotto (dal broker, via --config)
    decimals: int = 2
    priority: str = "normale"            # alta | normale
    corr_group: str | None = None        # stesso gruppo = non opportunità indipendenti
    currencies: tuple[str, ...] = ("USD",)  # valute delle notizie macro che lo muovono
    has_real_volume: bool = True         # False: solo tick-volume / nessun volume (VWAP ponderata a tempo)
    min_atr_pct: float = 0.0             # ATR 5m minimo in % del prezzo (volatilità troppo bassa)
    windows: tuple[tuple[str, str], ...] = ()  # fasce italiane (HH:MM) indicative
    vwap_anchor: str = "cme"             # cme | xetra | utc (inizio della sessione VWAP)
    size_step: float = 0.01              # passo minimo della quantità sul broker


UNIVERSE: tuple[Instrument, ...] = (
    # Materie prime
    Instrument("xauusd", "Oro XAU/USD", "commodity", "GC=F", 0.35, decimals=2, priority="alta",
               min_atr_pct=0.020, windows=(("08:00", "10:30"), ("14:30", "17:30"))),
    Instrument("usoil", "WTI USOIL", "commodity", "CL=F", 0.03, decimals=2, priority="alta",
               corr_group="petrolio", min_atr_pct=0.040, windows=(("09:00", "11:00"), ("14:30", "17:30"))),
    Instrument("copper", "Rame", "commodity", "HG=F", 0.004, decimals=4, min_atr_pct=0.030,
               currencies=("USD", "CNY"), windows=(("09:00", "11:00"), ("14:30", "17:30"))),
    Instrument("brent", "Brent", "commodity", "BZ=F", 0.03, decimals=2, corr_group="petrolio",
               min_atr_pct=0.040, windows=(("09:00", "11:00"), ("14:30", "17:30"))),
    # Indici
    Instrument("nas100", "NASDAQ 100", "index", "NQ=F", 1.5, decimals=1, corr_group="usa_indici",
               min_atr_pct=0.030, windows=(("14:30", "17:30"), ("19:00", "21:00"))),
    Instrument("spx500", "S&P 500", "index", "ES=F", 0.5, decimals=1, corr_group="usa_indici",
               min_atr_pct=0.025, windows=(("14:30", "17:30"),)),
    Instrument("ger40", "DAX 40", "index", "^GDAXI", 1.5, decimals=1, currencies=("EUR",),
               has_real_volume=False, vwap_anchor="xetra", min_atr_pct=0.025, windows=(("08:00", "10:30"), ("14:30", "17:30"))),
    # Forex (volume = solo tick-volume o assente: VWAP non ponderata sul volume reale)
    Instrument("eurusd", "EUR/USD", "forex", "EURUSD=X", 0.00008, decimals=5, currencies=("EUR", "USD"),
               has_real_volume=False, min_atr_pct=0.008, windows=(("08:00", "10:30"), ("14:30", "17:30"))),
    Instrument("gbpusd", "GBP/USD", "forex", "GBPUSD=X", 0.00012, decimals=5, currencies=("GBP", "USD"),
               has_real_volume=False, min_atr_pct=0.010, windows=(("08:00", "10:30"), ("14:30", "17:30"))),
    Instrument("usdjpy", "USD/JPY", "forex", "JPY=X", 0.012, decimals=3, currencies=("USD", "JPY"),
               has_real_volume=False, min_atr_pct=0.010, windows=(("08:00", "10:30"), ("14:30", "17:30"))),
    # Criptovalute
    Instrument("btcusd", "BTC/USD", "crypto", "BTC-USD", 25.0, decimals=0, corr_group="cripto", vwap_anchor="utc",
               min_atr_pct=0.060, windows=(("14:30", "17:30"), ("19:00", "21:00"))),
    Instrument("ethusd", "ETH/USD", "crypto", "ETH-USD", 1.5, decimals=2, corr_group="cripto", vwap_anchor="utc",
               min_atr_pct=0.080, windows=(("14:30", "17:30"), ("19:00", "21:00"))),
)


@dataclass(frozen=True)
class StrategyParams:
    # Indicatori
    ema_fast: int = 9
    ema_slow: int = 21
    ema_trend: int = 50
    trend15_fast: int = 20       # regola "EMA 20 vs EMA 50 sul 15 minuti"
    trend15_slow: int = 50
    rsi_period: int = 14
    atr_period: int = 14
    # Bande RSI
    rsi_long: tuple[float, float] = (52.0, 68.0)
    rsi_short: tuple[float, float] = (32.0, 48.0)
    # Ritracciamento: entro quante candele 5m e con quale tolleranza (in ATR) dal livello
    pullback_lookback: int = 6
    pullback_tolerance_atr: float = 0.25
    # Ingresso / anti-inseguimento
    entry_buffer_atr: float = 0.02       # oltre il massimo/minimo della candela di conferma
    max_chase_atr: float = 0.30          # se il prezzo è già oltre il livello di più di così: niente
    entry_valid_minutes: int = 5         # l'ordine stop vale per la candela 5m successiva
    # Stop e target
    sl_atr: float = 1.2
    structural_buffer_atr: float = 0.10
    max_risk_atr: float = 2.0            # stop strutturale accettato solo fino a 2 ATR
    tp1_r: float = 1.5
    tp2_r: float = 2.0
    time_stop_minutes: int = 15
    partial_tp1: float = 0.5             # quota chiusa a TP1, il resto punta a TP2
    breakeven_after_tp1: bool = True     # dopo TP1 lo stop va al prezzo di entrata (mai più lontano)
    # Filtri
    max_cost_tp1_ratio: float = 0.15     # costi totali <= 15% del profitto a TP1
    max_spread_atr: float = 0.25         # spread > 25% dell'ATR 5m = spread eccessivo
    min_atr_ratio: float = 0.6           # ATR 5m attuale vs mediana recente: sotto = mercato fermo
    min_volume_ratio: float = 0.3        # volume ultime 6 candele vs mediana: sotto = liquidità scarsa
    max_data_age_minutes: int = 12       # dati 5m più vecchi: mercato chiuso o illiquido
    news_block_before_min: int = 15
    news_block_after_min: int = 15
    # Soglie di punteggio
    score_observe: int = 65
    score_valid: int = 75
    score_priority: int = 85


@dataclass(frozen=True)
class RiskParams:
    capital: float = 10_000.0
    risk_pct: float = 0.25           # % per operazione
    max_trades_per_day: int = 3
    max_consecutive_losses: int = 2
    daily_stop_pct: float = -0.75
    max_open_positions: int = 1
    min_rr: float = 1.5


@dataclass(frozen=True)
class Settings:
    universe: tuple[Instrument, ...] = UNIVERSE
    strategy: StrategyParams = field(default_factory=StrategyParams)
    risk: RiskParams = field(default_factory=RiskParams)
    demo_mode: bool = True

    def instrument(self, key: str) -> Instrument:
        for inst in self.universe:
            if inst.key == key:
                return inst
        raise KeyError(key)


def _apply(obj, values: dict):
    clean = {}
    for k, v in values.items():
        if not hasattr(obj, k):
            raise KeyError(f"parametro sconosciuto: {k}")
        clean[k] = tuple(v) if isinstance(v, list) else v
    return replace(obj, **clean)


def load_overrides(path: str | Path | None) -> Settings:
    """JSON opzionale: {"risk": {...}, "strategy": {...}, "instruments": {"xauusd": {...}}, "enabled": [...]}."""
    settings = Settings()
    if not path:
        return settings
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    strategy = _apply(settings.strategy, data.get("strategy", {}))
    risk = _apply(settings.risk, data.get("risk", {}))
    per_inst = data.get("instruments", {})
    universe = tuple(_apply(i, per_inst.get(i.key, {})) for i in settings.universe)
    enabled = data.get("enabled")
    if enabled:
        universe = tuple(i for i in universe if i.key in set(enabled))
    return Settings(universe=universe, strategy=strategy, risk=risk, demo_mode=data.get("demo_mode", True))
