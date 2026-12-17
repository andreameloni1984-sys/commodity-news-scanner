"""Candele 1m / 5m / 15m da Yahoo Finance (chart API pubblica).

Limiti Yahoo: 1m solo ultimi 7 giorni, 5m/15m ultimi 60 giorni. I simboli sono futures,
indici o cambi usati come proxy del CFD: i prezzi del broker possono differire di qualche
punto (base). Su forex il volume è assente/tick-volume.
"""
from __future__ import annotations

import time as _time
from dataclasses import dataclass
from datetime import datetime, timezone

import requests

_URL = "https://{host}.finance.yahoo.com/v8/finance/chart/{symbol}"
_HOSTS = ("query1", "query2")
_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; intraday515/1.0)"}
INTERVAL_SECONDS = {"1m": 60, "5m": 300, "15m": 900}


class DataError(RuntimeError):
    pass


@dataclass
class Candles:
    symbol: str
    interval: str
    time: list[datetime]       # apertura della candela, UTC
    open: list[float]
    high: list[float]
    low: list[float]
    close: list[float]
    volume: list[float]

    def __len__(self) -> int:
        return len(self.close)

    def upto(self, n: int) -> "Candles":
        return Candles(self.symbol, self.interval, self.time[:n], self.open[:n], self.high[:n],
                       self.low[:n], self.close[:n], self.volume[:n])

    def completed(self, now: datetime) -> "Candles":
        """Solo candele chiuse: la candela in corso non entra mai nei calcoli."""
        step = INTERVAL_SECONDS[self.interval]
        n = len(self)
        while n and (self.time[n - 1].timestamp() + step) > now.timestamp():
            n -= 1
        return self.upto(n)

    def index_closed_by(self, t: datetime) -> int:
        """Numero di candele chiuse all'istante t (ricerca binaria)."""
        step = INTERVAL_SECONDS[self.interval]
        lo, hi, target = 0, len(self), t.timestamp() - step
        while lo < hi:
            mid = (lo + hi) // 2
            if self.time[mid].timestamp() <= target:
                lo = mid + 1
            else:
                hi = mid
        return lo


def parse_chart(symbol: str, interval: str, payload: dict) -> Candles:
    try:
        res = payload["chart"]["result"][0]
        q = res["indicators"]["quote"][0]
        stamps = res["timestamp"]
    except (KeyError, IndexError, TypeError) as exc:
        raise DataError(f"risposta inattesa per {symbol}") from exc
    rows = []
    for i, ts in enumerate(stamps):
        o, h, l, c = (q[k][i] for k in ("open", "high", "low", "close"))
        if None in (o, h, l, c):
            continue
        v = (q.get("volume") or [None] * len(stamps))[i] or 0.0
        rows.append((datetime.fromtimestamp(ts, tz=timezone.utc), float(o), float(h), float(l), float(c), float(v)))
    if not rows:
        raise DataError(f"nessuna candela per {symbol} {interval}")
    cols = list(zip(*rows))
    return Candles(symbol, interval, list(cols[0]), list(cols[1]), list(cols[2]), list(cols[3]),
                   list(cols[4]), list(cols[5]))


def fetch(symbol: str, interval: str, range_: str, session: requests.Session | None = None,
          sleep=_time.sleep) -> Candles:
    http = session or requests.Session()
    last = None
    for attempt in range(4):
        host = _HOSTS[attempt % 2]
        try:
            r = http.get(_URL.format(host=host, symbol=symbol), headers=_HEADERS, timeout=20,
                         params={"interval": interval, "range": range_, "includePrePost": "true"})
            if r.status_code == 200:
                return parse_chart(symbol, interval, r.json())
            last = f"HTTP {r.status_code}"
        except (requests.RequestException, ValueError) as exc:
            last = type(exc).__name__
        sleep(2 + attempt * 3)
    raise DataError(f"{symbol} {interval}: {last}")


def fetch_set(symbol: str, live: bool = True, session=None) -> dict[str, Candles]:
    """Le tre serie per uno strumento. live=False: storico più lungo per il backtest."""
    if live:
        plan = {"15m": "5d", "5m": "5d", "1m": "1d"}
    else:
        plan = {"15m": "60d", "5m": "60d", "1m": "7d"}
    return {iv: fetch(symbol, iv, rng, session=session) for iv, rng in plan.items()}
