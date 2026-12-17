"""Scansione in tempo reale: analizza tutto l'universo e restituisce al massimo 3 opportunità."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from . import data as data_mod
from . import news as news_mod
from .config import Instrument, Settings
from .risk import DayState, can_open
from .strategy import Setup, build_15m, build_5m, check_trigger, evaluate_at

log = logging.getLogger("intraday515.scan")


@dataclass
class ScanResult:
    signals: list[Setup] = field(default_factory=list)
    observations: list[Setup] = field(default_factory=list)
    discarded: list[Setup] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)
    blocked_reason: str | None = None
    calendar_ok: bool = True


def analyze_instrument(inst: Instrument, sets: dict, now: datetime, settings: Settings,
                       events) -> Setup | None:
    p = settings.strategy
    c15 = sets["15m"].completed(now)
    c5 = sets["5m"].completed(now)
    c1_raw = sets.get("1m")
    if len(c5) < 120 or len(c15) < p.trend15_slow + 10:
        raise data_mod.DataError("storico insufficiente")
    s = evaluate_at(inst, build_5m(c5, inst, p), build_15m(c15, p), len(c5) - 1, len(c15) - 1, p)
    if s is None:
        raise data_mod.DataError("indicatori non calcolabili")
    age = now - s.time
    if age > timedelta(minutes=p.max_data_age_minutes):
        s.rejections.append(f"dati fermi da {int(age.total_seconds() // 60)} min (mercato chiuso/illiquido)")
    c1 = c1_raw.completed(now) if c1_raw is not None else None
    last = c1_raw.close[-1] if c1_raw is not None and len(c1_raw) else None
    check_trigger(s, c1, now, p, last)
    ev = news_mod.blocking_event(inst, now, events, p.news_block_before_min, p.news_block_after_min)
    if ev:
        s.rejections.append(f"notizia ad alto impatto: {ev.currency} {ev.title} ({ev.time:%H:%M} UTC)")
    if s.entry_status == "INSEGUIMENTO":
        s.rejections.append("prezzo già oltre l'ingresso: non inseguire")
    return s


def select(setups: list[Setup], state: DayState, settings: Settings) -> tuple[list[Setup], str | None]:
    """Migliori opportunità, una per gruppo correlato, entro i limiti del giorno."""
    rp = settings.risk
    ok, reason = can_open(state, rp)
    if not ok and "posizione aperta" not in reason:
        return [], reason
    ranked = sorted((s for s in setups if s.is_signal),
                    key=lambda s: (s.score, s.instrument.priority == "alta"), reverse=True)
    chosen, groups = [], set()
    for s in ranked:
        g = s.instrument.corr_group or s.instrument.key
        if g in groups:
            s.rejections.append("correlato a un segnale migliore")
            continue
        allowed, why = can_open(state, rp, s.instrument, s.direction)
        if not allowed and "correlata" in why:
            s.rejections.append(why)
            continue
        groups.add(g)
        chosen.append(s)
    remaining = max(0, rp.max_trades_per_day - len(state.trades))
    return chosen[:min(3, remaining)], (reason if not ok else None)


def scan(settings: Settings, state: DayState, now: datetime, fetcher=data_mod.fetch_set, events="auto") -> ScanResult:
    res = ScanResult()
    if events == "auto":
        events = news_mod.fetch_events()
        res.calendar_ok = events is not None
    setups = []
    for inst in settings.universe:
        try:
            sets = fetcher(inst.yahoo)
            s = analyze_instrument(inst, sets, now, settings, events)
        except data_mod.DataError as exc:
            res.errors[inst.key] = str(exc)
            continue
        setups.append(s)
    res.signals, res.blocked_reason = select(setups, state, settings)
    chosen = {id(s) for s in res.signals}
    for s in sorted(setups, key=lambda s: s.score, reverse=True):
        if id(s) in chosen:
            continue
        (res.observations if s.score >= settings.strategy.score_observe else res.discarded).append(s)
    return res
