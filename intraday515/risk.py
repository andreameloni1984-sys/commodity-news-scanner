"""Gestione del capitale: quantità, limiti giornalieri e stato delle operazioni (manuali)."""
from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .config import Instrument, RiskParams

ROME = ZoneInfo("Europe/Rome")


def position_size(capital: float, risk_pct: float, stop_distance: float, inst: Instrument) -> float | None:
    """Q = Capitale × Rischio% / (Distanza SL × Valore punto), arrotondata per difetto al passo del broker.

    None se il valore punto del broker non è stato impostato: meglio nessuna quantità che una sbagliata."""
    if not inst.point_value or inst.point_value <= 0:
        return None
    if stop_distance <= 0:
        return 0.0
    raw = capital * risk_pct / 100.0 / (stop_distance * inst.point_value)
    step = inst.size_step or 0.01
    return round(math.floor(raw / step + 1e-9) * step, 8)


@dataclass
class Trade:
    key: str
    direction: str
    corr_group: str | None
    opened: str
    result_r: float | None = None     # None = ancora aperta
    pnl_pct: float | None = None


@dataclass
class DayState:
    day: str
    trades: list[Trade] = field(default_factory=list)

    @property
    def open_trades(self) -> list[Trade]:
        return [t for t in self.trades if t.result_r is None]

    @property
    def closed(self) -> list[Trade]:
        return [t for t in self.trades if t.result_r is not None]

    @property
    def pnl_pct(self) -> float:
        return sum(t.pnl_pct or 0.0 for t in self.closed)

    @property
    def consecutive_losses(self) -> int:
        n = 0
        for t in reversed(self.closed):
            if (t.result_r or 0) < 0:
                n += 1
            else:
                break
        return n


def can_open(state: DayState, rp: RiskParams, inst: Instrument | None = None, direction: str | None = None) -> tuple[bool, str]:
    if len(state.trades) >= rp.max_trades_per_day:
        return False, f"raggiunte le {rp.max_trades_per_day} operazioni del giorno"
    if state.consecutive_losses >= rp.max_consecutive_losses:
        return False, f"{state.consecutive_losses} perdite consecutive: stop per oggi"
    if state.pnl_pct <= rp.daily_stop_pct:
        return False, f"stop giornaliero raggiunto ({state.pnl_pct:.2f}%)"
    if len(state.open_trades) >= rp.max_open_positions:
        return False, "c'è già una posizione aperta"
    if inst is not None and inst.corr_group:
        for t in state.open_trades:
            if t.corr_group == inst.corr_group and t.direction == direction:
                return False, f"posizione correlata già aperta ({t.key})"
    return True, "ok"


def today(now: datetime) -> str:
    return now.astimezone(ROME).strftime("%Y-%m-%d")


def load(path: str | Path, now: datetime) -> DayState:
    p = Path(path)
    day = today(now)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if data.get("day") == day:
            return DayState(day, [Trade(**t) for t in data.get("trades", [])])
    except (OSError, ValueError, TypeError):
        pass
    return DayState(day)


def save(path: str | Path, state: DayState) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"day": state.day, "trades": [asdict(t) for t in state.trades]}, indent=2), encoding="utf-8")
