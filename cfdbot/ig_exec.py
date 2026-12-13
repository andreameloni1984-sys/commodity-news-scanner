"""Ordini e barre giornaliere IG per Gagarin, solo sul conto DEMO.

Estende il client di sola lettura (ig_client) con apertura e chiusura di posizioni,
conferma, storico operazioni e prezzi storici giornalieri. Il client rifiuta qualunque
ambiente diverso da demo (load_config). Attivazione: IG_TRADING=on più i secret IG.

Riferimenti IG verificati: POST /positions/otc v2, DELETE /positions/otc v1,
GET /confirms/{dealReference} v1, GET /history/transactions v2,
GET /prices/{epic}/{resolution}/{numPoints} v2 (con allowance di dati).
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timezone

import requests

from .data import Bars
from .ig_client import IGAPIError, IGClient, IGConfigError, TIMEOUT, load_config


def exec_config(env=None) -> dict | None:
    """Configurazione del conto demo, oppure None se il trading IG è spento o incompleto."""
    env = os.environ if env is None else env
    if (env.get("IG_TRADING") or "").strip().lower() != "on":
        return None
    try:
        return load_config(env)
    except IGConfigError as exc:
        if "IG_ENV" in str(exc):
            raise
        logging.warning("[IG] trading spento: %s", exc)
        return None


def _code(resp) -> str:
    try:
        value = resp.json().get("errorCode")
    except Exception:  # risposta senza JSON
        return ""
    return f" ({value})" if isinstance(value, str) and value else ""


def _stamp(text: str) -> datetime | None:
    """Data IG in ISO ('2026-12-10T00:00:00') o nel formato v2 ('2026/12/10 00:00:00')."""
    if not text:
        return None
    for candidate in (text.replace("Z", "+00:00"), text.replace("/", "-")):
        try:
            when = datetime.fromisoformat(candidate)
            return when if when.tzinfo else when.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def _mid(node: dict | None) -> float | None:
    if not isinstance(node, dict):
        return None
    bid, ask = node.get("bid"), node.get("ask")
    if bid is not None and ask is not None:
        return (float(bid) + float(ask)) / 2
    last = node.get("lastTraded")
    return float(last) if last is not None else None


def to_bars(epic: str, prices: list[dict]) -> Bars:
    """Barre IG (prezzo medio bid/ask) nel formato Bars del bot. Le barre senza prezzi sono scartate."""
    rows = []
    for row in prices:
        when = _stamp(row.get("snapshotTimeUTC") or row.get("snapshotTime") or "")
        values = [_mid(row.get(k)) for k in ("openPrice", "highPrice", "lowPrice", "closePrice")]
        if when is None or any(v is None for v in values):
            continue
        rows.append((when, *values))
    rows.sort(key=lambda r: r[0])
    return Bars(symbol=epic, time=[r[0] for r in rows], open=[r[1] for r in rows],
                high=[r[2] for r in rows], low=[r[3] for r in rows], close=[r[4] for r in rows],
                source="ig")


class IGExec(IGClient):
    """Client IG con scrittura solo per il conto demo."""

    def _post(self, path: str, body: dict, version: str) -> dict:
        resp = self._http.post(f"{self._cfg['base']}{path}", json=body,
                               headers=self._headers(version), timeout=TIMEOUT)
        if resp.status_code not in (200, 201):
            raise IGAPIError(f"{path}: HTTP {resp.status_code}{_code(resp)}")
        return resp.json()

    def open_position(self, body: dict) -> str:
        return self._post("/positions/otc", body, "2").get("dealReference", "")

    def close_position(self, body: dict) -> str:
        resp = self._http.request("DELETE", f"{self._cfg['base']}/positions/otc", json=body,
                                  headers=self._headers("1"), timeout=TIMEOUT)
        if resp.status_code not in (200, 201):
            raise IGAPIError(f"chiusura: HTTP {resp.status_code}{_code(resp)}")
        return resp.json().get("dealReference", "")

    def confirm(self, deal_reference: str) -> dict:
        return self._get("/confirms/" + requests.utils.quote(deal_reference, safe=""), "1")

    def open_deals(self) -> list[dict]:
        """Posizioni aperte: dealId, epic, direction, size, level."""
        out = []
        for row in self.positions():
            position, market = row.get("position", {}), row.get("market", {})
            out.append({"dealId": position.get("dealId"), "epic": market.get("epic"),
                        "direction": position.get("direction"), "size": position.get("size"),
                        "level": position.get("level")})
        return out

    def transactions(self, span_seconds: int = 7 * 24 * 3600) -> list[dict]:
        """Storico operazioni. Senza maxSpanSeconds IG restituisce solo gli ultimi 10 minuti."""
        resp = self._http.get(f"{self._cfg['base']}/history/transactions",
                              params={"maxSpanSeconds": span_seconds, "pageSize": 200},
                              headers=self._headers("2"), timeout=TIMEOUT)
        if resp.status_code != 200:
            raise IGAPIError(f"storico: HTTP {resp.status_code}{_code(resp)}")
        return resp.json().get("transactions", [])

    def daily_prices(self, epic: str, num_points: int) -> tuple[list[dict], int | None]:
        """Ultime N barre giornaliere e allowance residua di dati storici."""
        path = f"/prices/{requests.utils.quote(epic, safe='')}/DAY/{int(num_points)}"
        data = self._get(path, "2")
        allowance = (data.get("allowance") or {}).get("remainingAllowance")
        return data.get("prices", []), allowance

    def hourly_prices(self, epic: str, num_points: int) -> tuple[list[dict], int | None]:
        """Ultime N candele orarie con bid e ask, e allowance residua di dati storici."""
        path = f"/prices/{requests.utils.quote(epic, safe='')}/HOUR/{int(num_points)}"
        data = self._get(path, "2")
        allowance = (data.get("allowance") or {}).get("remainingAllowance")
        return data.get("prices", []), allowance


def transactions_check(env=None, http=None, ore: int = 48) -> str:
    """Solo lettura: operazioni delle ultime ore sul conto demo. Nessun identificativo di conto."""
    client = IGExec(load_config(env), http=http)
    client.login()
    rows = client.transactions(span_seconds=ore * 3600)
    if not rows:
        return f"nessuna operazione nelle ultime {ore} ore"
    return "\n".join(
        f"{r.get('dateUtc')} | {r.get('instrumentName')} | {r.get('reference')} | {r.get('cashTransaction') or ''} | "
        f"taglia {r.get('size')} | apertura {r.get('openLevel')} | chiusura {r.get('closeLevel')} | "
        f"risultato {r.get('profitAndLoss')}"
        for r in rows)

