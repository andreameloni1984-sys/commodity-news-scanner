"""Prezzi da Yahoo Finance (chart API pubblica, nessuna chiave).

Yahoo a volte rifiuta le richieste ("429 troppe richieste"), soprattutto dai server
condivisi di GitHub. Per questo fetch():
* alterna i due indirizzi equivalenti di Yahoo (query1 e query2) e aspetta di più dopo un 429;
* se tutto fallisce usa l'ultima copia scaricata (BARS_CACHE_DIR), se ha meno di 3 ore.
  La copia ha l'ora del suo ultimo prezzo: i controlli sull'età del prezzo impediscono
  segnali nuovi su dati vecchi, mentre stop e target vengono ricontrollati sullo storico
  al giro successivo.
"""
from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

_URL = "https://{host}.finance.yahoo.com/v8/finance/chart/{symbol}"
_HOSTS = ("query1", "query2")
_WAIT_429 = (3, 8, 15)
_WAIT_OTHER = (2, 4, 6)
CACHE_MAX_AGE = timedelta(hours=3)
log = logging.getLogger("cfdbot.data")
_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; cfd-signals-bot/1.0)"}


class DataError(RuntimeError):
    pass


@dataclass
class Bars:
    symbol: str
    time: list[datetime]
    open: list[float]
    high: list[float]
    low: list[float]
    close: list[float]
    last_price: float | None = None
    last_price_time: datetime | None = None
    source: str = "yahoo"   # "oanda"/"twelvedata" (prezzi spot), "kraken" (cripto) o "yahoo" (future / riserva)

    def __len__(self) -> int:
        return len(self.close)

    def upto(self, n: int) -> "Bars":
        """Prime n barre (per backtest e per escludere la barra in corso)."""
        return Bars(self.symbol, self.time[:n], self.open[:n], self.high[:n], self.low[:n], self.close[:n],
                    self.last_price, self.last_price_time, self.source)


def parse_chart(symbol: str, payload: dict) -> Bars:
    try:
        result = payload["chart"]["result"][0]
        quote = result["indicators"]["quote"][0]
        stamps = result["timestamp"]
    except (KeyError, IndexError, TypeError) as exc:
        raise DataError(f"risposta inattesa per {symbol}") from exc
    rows = []
    for i, ts in enumerate(stamps):
        vals = [quote[k][i] for k in ("open", "high", "low", "close")]
        if None in vals:
            continue
        rows.append((datetime.fromtimestamp(ts, tz=timezone.utc), *map(float, vals)))
    if not rows:
        raise DataError(f"nessuna barra per {symbol}")
    meta = result.get("meta", {})
    lp, lt = meta.get("regularMarketPrice"), meta.get("regularMarketTime")
    return Bars(
        symbol=symbol,
        time=[r[0] for r in rows], open=[r[1] for r in rows], high=[r[2] for r in rows],
        low=[r[3] for r in rows], close=[r[4] for r in rows],
        last_price=float(lp) if lp else rows[-1][4],
        last_price_time=datetime.fromtimestamp(lt, tz=timezone.utc) if lt else rows[-1][0],
    )


def _cache_file(symbol: str, range_: str, interval: str) -> Path | None:
    folder = os.getenv("BARS_CACHE_DIR", "").strip()
    if not folder:
        return None
    safe = "".join(ch if ch.isalnum() else "_" for ch in f"{symbol}_{range_}_{interval}")
    return Path(folder) / f"{safe}.json"


def _save_cache(path: Path | None, bars: Bars) -> None:
    if path is None:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "saved": datetime.now(timezone.utc).isoformat(), "symbol": bars.symbol,
            "time": [t.isoformat() for t in bars.time], "open": bars.open, "high": bars.high,
            "low": bars.low, "close": bars.close, "last_price": bars.last_price,
            "last_price_time": bars.last_price_time.isoformat() if bars.last_price_time else None,
            "source": bars.source,
        }), encoding="utf-8")
    except OSError as exc:
        log.warning("Copia dei prezzi non salvata: %s", exc)


def _load_cache(path: Path | None, now: datetime) -> Bars | None:
    if path is None:
        return None
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        if now - datetime.fromisoformat(d["saved"]) > CACHE_MAX_AGE:
            return None
        return Bars(d["symbol"], [datetime.fromisoformat(t) for t in d["time"]], d["open"], d["high"],
                    d["low"], d["close"], d.get("last_price"),
                    datetime.fromisoformat(d["last_price_time"]) if d.get("last_price_time") else None,
                    d.get("source", "yahoo"))
    except (OSError, ValueError, KeyError, TypeError):
        return None


# --------------------------------------------------------------------------- fonti principali
# OANDA (conto demo, chiave in OANDA_TOKEN): prezzi CFD come quelli di Trading 212 (oro spot, indici CFD),
# in tempo reale. Kraken: cripto, senza chiave. Yahoo resta la riserva e la fonte degli storici lunghi.
OANDA_URL = "https://api-fxpractice.oanda.com/v3/instruments/{inst}/candles"
OANDA = {"GC=F": "XAU_USD", "CL=F": "WTICO_USD", "BZ=F": "BCO_USD", "SI=F": "XAG_USD", "^GSPC": "SPX500_USD",
         "ES=F": "SPX500_USD", "^NDX": "NAS100_USD", "NQ=F": "NAS100_USD", "YM=F": "US30_USD", "EURUSD=X": "EUR_USD"}
OANDA_GRAN = {"1d": ("D", 1), "1h": ("H1", 24), "15m": ("M15", 96), "5m": ("M5", 288)}
# Twelve Data (chiave gratuita, solo email, TWELVEDATA_KEY): oro spot XAU/USD, come il CFD Gold di
# Trading 212. Solo l'oro, per restare nel limite gratuito (800 richieste al giorno, 8 al minuto).
TWELVE_URL = "https://api.twelvedata.com/time_series"
TWELVE = {"GC=F": "XAU/USD"}
TWELVE_GRAN = {"1d": ("1day", 1), "1h": ("1h", 24), "15m": ("15min", 96), "5m": ("5min", 288)}
KRAKEN_URL = "https://api.kraken.com/0/public/OHLC"
KRAKEN = {"BTC-USD": "XBTUSD", "ETH-USD": "ETHUSD"}
KRAKEN_GRAN = {"1d": 1440, "1h": 60, "15m": 15, "5m": 5}


def _range_days(range_: str) -> int:
    n = int("".join(ch for ch in range_ if ch.isdigit()) or 1)
    return n * {"d": 1, "o": 31, "y": 366}.get(range_[-1], 1) if not range_.endswith("mo") else n * 31


# Capital.com (conto reale, sola lettura dei prezzi): prima fonte se ci sono le credenziali CAPITAL_*.
# Sono prezzi CFD: dal 16 dicembre 2026 sostituiscono i futures di Yahoo per il bot paper e il briefing
# (decisione del titolare, vedi GAGARIN_RESEARCH_LOG.md). Gli ordini IG non passano da qui.
CAPITAL_URL = "https://api-capital.backend-capital.com/api/v1"
CAPITAL = {"GC=F": "GOLD", "CL=F": "OIL_CRUDE", "BZ=F": "OIL_BRENT", "^GSPC": "US500", "^NDX": "US100"}
CAPITAL_GRAN = {"1d": ("DAY", 1), "1h": ("HOUR", 24), "15m": ("MINUTE_15", 96), "5m": ("MINUTE_5", 288)}
_CAPITAL_SESSION: dict[str, str] = {}


def _capital_mid(node) -> float | None:
    if not isinstance(node, dict) or node.get("bid") is None or node.get("ask") is None:
        return None
    return (float(node["bid"]) + float(node["ask"])) / 2


def _capital_headers(http) -> dict | None:
    key = os.getenv("CAPITAL_API_KEY", "").strip()
    identifier = os.getenv("CAPITAL_IDENTIFIER", "").strip()
    password = os.getenv("CAPITAL_PASSWORD", "").strip()
    if not (key and identifier and password):
        return None
    if not _CAPITAL_SESSION:
        resp = http.post(f"{CAPITAL_URL}/session",
                         json={"identifier": identifier, "password": password, "encryptedPassword": False},
                         headers={"X-CAP-API-KEY": key, "Content-Type": "application/json"}, timeout=20)
        if resp.status_code != 200:
            raise DataError(f"Capital: login HTTP {resp.status_code}")
        _CAPITAL_SESSION.update({"X-CAP-API-KEY": key, "CST": resp.headers.get("CST", ""),
                                 "X-SECURITY-TOKEN": resp.headers.get("X-SECURITY-TOKEN", "")})
    return dict(_CAPITAL_SESSION)


def _capital(symbol: str, range_: str, interval: str, http) -> Bars | None:
    epic, gran = CAPITAL.get(symbol), CAPITAL_GRAN.get(interval)
    if not epic or not gran or _range_days(range_) > 3 * 366:
        return None
    headers = _capital_headers(http)
    if headers is None:
        return None
    resolution, per_day = gran
    r = http.get(f"{CAPITAL_URL}/prices/{epic}",
                 params={"resolution": resolution, "max": min(1000, _range_days(range_) * per_day)},
                 headers=headers, timeout=20)
    if r.status_code == 401:   # sessione scaduta: la prossima chiamata fa login di nuovo
        _CAPITAL_SESSION.clear()
    r.raise_for_status()
    rows = []
    for c in r.json().get("prices", []):
        t = datetime.fromisoformat(c["snapshotTimeUTC"]).replace(tzinfo=timezone.utc)
        if resolution == "DAY" and t.weekday() >= 5:
            continue   # candele del fine settimana: non sono sedute
        values = [_capital_mid(c.get(k)) for k in ("openPrice", "highPrice", "lowPrice", "closePrice")]
        if None in values:
            continue
        rows.append((t, *values))
    if not rows:
        raise DataError(f"nessuna barra Capital per {symbol}")
    rows.sort(key=lambda x: x[0])
    return Bars(symbol, [x[0] for x in rows], [x[1] for x in rows], [x[2] for x in rows], [x[3] for x in rows],
                [x[4] for x in rows], rows[-1][4], datetime.now(timezone.utc), "capital")


def _oanda(symbol: str, range_: str, interval: str, http) -> Bars | None:
    token, inst = os.getenv("OANDA_TOKEN", "").strip(), OANDA.get(symbol)
    if not token or not inst or interval not in OANDA_GRAN or _range_days(range_) > 3 * 366:
        return None
    gran, per_day = OANDA_GRAN[interval]
    params = {"granularity": gran, "price": "M", "count": min(5000, _range_days(range_) * per_day)}
    if gran == "D":
        params.update({"dailyAlignment": 0, "alignmentTimezone": "UTC"})
    r = http.get(OANDA_URL.format(inst=inst), params=params, timeout=20,
                 headers={"Authorization": f"Bearer {token}", "Accept-Datetime-Format": "UNIX"})
    r.raise_for_status()
    rows = []
    for c in r.json().get("candles", []):
        t = datetime.fromtimestamp(float(c["time"]), tz=timezone.utc)
        if gran == "D" and t.weekday() >= 5:
            continue   # candele della domenica sera (mercati che riaprono): non sono una seduta
        m = c["mid"]
        rows.append((t, float(m["o"]), float(m["h"]), float(m["l"]), float(m["c"])))
    if not rows:
        raise DataError(f"nessuna barra OANDA per {symbol}")
    return Bars(symbol, [x[0] for x in rows], [x[1] for x in rows], [x[2] for x in rows], [x[3] for x in rows],
                [x[4] for x in rows], rows[-1][4], datetime.now(timezone.utc), "oanda")


def _twelvedata(symbol: str, range_: str, interval: str, http) -> Bars | None:
    key, pair = os.getenv("TWELVEDATA_KEY", "").strip(), TWELVE.get(symbol)
    if not key or not pair or interval not in TWELVE_GRAN or _range_days(range_) > 3 * 366:
        return None
    gran, per_day = TWELVE_GRAN[interval]
    r = http.get(TWELVE_URL, timeout=20, params={"symbol": pair, "interval": gran, "timezone": "UTC", "apikey": key,
                                                  "outputsize": min(5000, _range_days(range_) * per_day)})
    r.raise_for_status()
    data = r.json()
    if data.get("status") != "ok":
        raise DataError(f"Twelve Data: {data.get('message', 'errore')}")
    rows = []
    for v in reversed(data.get("values", [])):      # Twelve Data dà prima le più recenti
        t = datetime.fromisoformat(v["datetime"]).replace(tzinfo=timezone.utc)
        if gran == "1day" and t.weekday() >= 5:
            continue
        rows.append((t, float(v["open"]), float(v["high"]), float(v["low"]), float(v["close"])))
    if not rows:
        raise DataError(f"nessuna barra Twelve Data per {symbol}")
    return Bars(symbol, [x[0] for x in rows], [x[1] for x in rows], [x[2] for x in rows], [x[3] for x in rows],
                [x[4] for x in rows], rows[-1][4], datetime.now(timezone.utc), "twelvedata")


def _kraken(symbol: str, range_: str, interval: str, http) -> Bars | None:
    pair = KRAKEN.get(symbol)
    if not pair or interval not in KRAKEN_GRAN:
        return None
    r = http.get(KRAKEN_URL, params={"pair": pair, "interval": KRAKEN_GRAN[interval]}, timeout=20)
    r.raise_for_status()
    data = r.json()
    if data.get("error"):
        raise DataError(f"Kraken: {data['error']}")
    key = next(k for k in data["result"] if k != "last")
    cut = datetime.now(timezone.utc) - timedelta(days=_range_days(range_))
    rows = [(datetime.fromtimestamp(x[0], tz=timezone.utc), *map(float, x[1:5])) for x in data["result"][key]]
    rows = [x for x in rows if x[0] >= cut]
    if not rows:
        raise DataError(f"nessuna barra Kraken per {symbol}")
    return Bars(symbol, [x[0] for x in rows], [x[1] for x in rows], [x[2] for x in rows], [x[3] for x in rows],
                [x[4] for x in rows], rows[-1][4], datetime.now(timezone.utc), "kraken")


def _n_barre(bars) -> object:
    """Numero di barre per il log; '?' se l'oggetto non ha la serie dei prezzi di chiusura."""
    close = getattr(bars, "close", None)
    return len(close) if close is not None else "?"


def fetch(symbol: str, range_: str = "2y", interval: str = "1d", session=None, sleep=time.sleep) -> Bars:
    http = session or requests
    if session is None:   # fonti principali; se non rispondono si passa a Yahoo
        for source in (_capital, _oanda, _twelvedata, _kraken):
            name = source.__name__[1:]
            try:
                bars = source(symbol, range_, interval, http)
            except (requests.RequestException, ValueError, KeyError, StopIteration, DataError) as exc:
                log.warning("%s: fonte %s non disponibile (%s), provo la successiva", symbol, name, exc)
                bars = None
            if bars is not None:
                # Ogni prezzo dice da quale fonte viene: senza questa riga, un cambio di fonte non si vede nei log.
                log.info("%s: prezzi da %s (%s barre, %s)", symbol, name, _n_barre(bars), interval)
                _save_cache(_cache_file(symbol, range_, interval), bars)
                return bars
    cache = _cache_file(symbol, range_, interval)
    last: Exception | None = None
    attempts = len(_WAIT_429) + 1
    for attempt in range(attempts):
        try:
            r = http.get(_URL.format(host=_HOSTS[attempt % len(_HOSTS)], symbol=symbol),
                         params={"range": range_, "interval": interval}, headers=_HEADERS, timeout=20)
            r.raise_for_status()
            bars = parse_chart(symbol, r.json())
            log.info("%s: prezzi da Yahoo (%s barre, %s)", symbol, _n_barre(bars), interval)
            _save_cache(cache, bars)
            return bars
        except (requests.RequestException, ValueError, DataError) as exc:
            last = exc
            if attempt < attempts - 1:
                limited = getattr(getattr(exc, "response", None), "status_code", None) == 429
                sleep((_WAIT_429 if limited else _WAIT_OTHER)[min(attempt, 2)])
    copy = _load_cache(cache, datetime.now(timezone.utc))
    if copy is not None:
        log.warning("%s: Yahoo non risponde (%s), uso l'ultima copia scaricata", symbol, last)
        return copy
    raise DataError(f"download fallito per {symbol}: {last}")


def completed_daily(bars: Bars, now: datetime) -> Bars:
    """Esclude la barra giornaliera di oggi (ancora in formazione)."""
    if bars.time and bars.time[-1].date() >= now.date():
        return bars.upto(len(bars) - 1)
    return bars
