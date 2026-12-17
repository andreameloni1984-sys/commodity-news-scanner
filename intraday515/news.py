"""Blocco notizie macro ad alto impatto (calendario settimanale ForexFactory/faireconomy)."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import requests

from .config import Instrument

CALENDAR_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
OIL_WORDS = ("crude oil", "oil inventories")
log = logging.getLogger("intraday515.news")


@dataclass(frozen=True)
class Event:
    time: datetime
    currency: str
    title: str
    impact: str


def parse(payload: list) -> list[Event]:
    out = []
    for e in payload or []:
        try:
            t = datetime.fromisoformat(str(e["date"])).astimezone(timezone.utc)
        except (KeyError, ValueError, TypeError):
            continue
        out.append(Event(t, str(e.get("country", "")).upper(), str(e.get("title", "")), str(e.get("impact", ""))))
    return out


def fetch_events(session=None) -> list[Event] | None:
    """None se il calendario non è raggiungibile: il chiamante lo segnala, non lo ignora."""
    try:
        r = (session or requests).get(CALENDAR_URL, timeout=15,
                                      headers={"User-Agent": "Mozilla/5.0 (compatible; intraday515/1.0)"})
        r.raise_for_status()
        return parse(r.json())
    except (requests.RequestException, ValueError) as exc:
        log.warning("Calendario macro non disponibile: %s", type(exc).__name__)
        return None


def _relevant(ev: Event, inst: Instrument) -> bool:
    title = ev.title.lower()
    if any(w in title for w in OIL_WORDS):
        return inst.corr_group == "petrolio" and ev.impact in ("High", "Medium")
    if ev.impact != "High":
        return False
    if inst.family in ("commodity", "crypto", "index") and ev.currency == "USD":
        return True   # dati USA forti muovono oro, petrolio, indici e cripto
    return ev.currency in inst.currencies


def blocking_event(inst: Instrument, now: datetime, events: list[Event] | None,
                   before_min: int = 15, after_min: int = 15) -> Event | None:
    for ev in events or []:
        if _relevant(ev, inst) and ev.time - timedelta(minutes=before_min) <= now <= ev.time + timedelta(minutes=after_min):
            return ev
    return None
