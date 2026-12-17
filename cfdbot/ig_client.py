"""Client IG REST in sola lettura, solo per il conto demo.

Legge sessione, conti e posizioni aperte. Non c'è nessuna funzione per aprire,
modificare o chiudere ordini. Il client rifiuta qualunque ambiente diverso da demo.

Credenziali dai secret di GitHub Actions (o variabili d'ambiente):
IG_API_KEY, IG_USERNAME, IG_PASSWORD. Nessun valore viene stampato.

Uso manuale: python -m cfdbot.ig_client
"""
from __future__ import annotations

import os
import sys
from collections.abc import Mapping

import requests

DEMO_BASE = "https://demo-api.ig.com/gateway/deal"
REQUIRED_SECRETS = ("IG_API_KEY", "IG_USERNAME", "IG_PASSWORD")
TIMEOUT = 20


def numero(valore):
    """IG restituisce spesso i numeri come stringhe ("1", "5.0"): qui diventano float, altrimenti None.

    Senza questa conversione prezzo * valueOfOnePip solleva TypeError (come sul conto di Stella, 17 dicembre 2026).
    """
    if valore is None or isinstance(valore, bool):
        return None
    try:
        return float(valore)
    except (TypeError, ValueError):
        return None


class IGConfigError(RuntimeError):
    """Configurazione mancante o ambiente non ammesso."""


class IGAPIError(RuntimeError):
    """Risposta IG non valida. Il messaggio non contiene credenziali."""


class IGPermessoError(IGAPIError):
    """IG nega un mercato per i permessi del conto (per esempio azioni non abilitate).

    Non è un guasto del bot e non si risolve nel codice: va registrato una volta al giorno, non a ogni giro.
    """


def errore_http(resp, contesto: str) -> IGAPIError:
    """Errore per una risposta HTTP non valida. Un 403 con codice 'unauthorised.*' è un permesso negato."""
    suffisso = _ig_error_code(resp)
    if resp.status_code == 403 and suffisso.strip(" ()").startswith("unauthorised."):
        return IGPermessoError(f"{contesto}: permesso negato dal conto IG{suffisso}")
    return IGAPIError(f"{contesto}: HTTP {resp.status_code}{suffisso}")


def load_config(env: Mapping[str, str] | None = None) -> dict:
    """Legge la configurazione. Rifiuta il live e segnala solo i nomi dei secret mancanti."""
    env = os.environ if env is None else env
    ig_env = (env.get("IG_ENV") or "demo").strip().lower()
    if ig_env != "demo":
        raise IGConfigError("IG_ENV deve essere 'demo': il client non opera sul conto live")
    missing = [name for name in REQUIRED_SECRETS if not (env.get(name) or "").strip()]
    if missing:
        raise IGConfigError("secret mancanti: " + ", ".join(missing))
    return {
        "base": DEMO_BASE,
        "api_key": env["IG_API_KEY"].strip(),
        "username": env["IG_USERNAME"].strip(),
        "password": env["IG_PASSWORD"],
    }


def _ig_error_code(resp) -> str:
    """Estrae il codice d'errore di IG (es. error.security.invalid-details). Non contiene credenziali."""
    try:
        code = resp.json().get("errorCode")
    except Exception:  # risposta senza JSON
        return ""
    return f" ({code})" if isinstance(code, str) and code else ""


class IGClient:
    """Client minimale: login, conti, posizioni. Solo richieste GET, tranne il login."""

    def __init__(self, cfg: dict, http=None):
        self._cfg = cfg
        self._http = http if http is not None else requests.Session()
        self._tokens: dict[str, str] | None = None

    def _headers(self, version: str, with_session: bool = True) -> dict:
        headers = {
            "X-IG-API-KEY": self._cfg["api_key"],
            "Accept": "application/json; charset=UTF-8",
            "Content-Type": "application/json; charset=UTF-8",
            "Version": version,
        }
        if with_session and self._tokens:
            headers.update(self._tokens)
        return headers

    def login(self) -> None:
        resp = self._http.post(
            f"{self._cfg['base']}/session",
            json={"identifier": self._cfg["username"], "password": self._cfg["password"]},
            headers=self._headers("2", with_session=False),
            timeout=TIMEOUT,
        )
        if resp.status_code != 200:
            raise IGAPIError(f"login fallito: HTTP {resp.status_code}{_ig_error_code(resp)}")
        cst = resp.headers.get("CST")
        token = resp.headers.get("X-SECURITY-TOKEN")
        if not cst or not token:
            raise IGAPIError("login senza token di sessione")
        self._tokens = {"CST": cst, "X-SECURITY-TOKEN": token}

    def _get(self, path: str, version: str) -> dict:
        if self._tokens is None:
            raise IGAPIError("chiamata prima del login")
        resp = self._http.get(f"{self._cfg['base']}{path}", headers=self._headers(version), timeout=TIMEOUT)
        if resp.status_code != 200:
            raise errore_http(resp, path)
        return resp.json()

    def accounts(self) -> list:
        return self._get("/accounts", "1").get("accounts", [])

    def positions(self) -> list:
        return self._get("/positions", "2").get("positions", [])

    def search_markets(self, term: str) -> list[dict]:
        """Cerca mercati per nome. Solo lettura: restituisce epic, nome, tipo e scadenza."""
        data = self._get("/markets?searchTerm=" + requests.utils.quote(term.strip()), "1")
        return [
            {"epic": m.get("epic"), "name": m.get("instrumentName"),
             "type": m.get("instrumentType"), "expiry": m.get("expiry")}
            for m in data.get("markets", [])
        ]


    def market_details(self, epic: str) -> dict:
        """Regole di negoziazione di un epic. Solo lettura: nessun dato di conto."""
        data = self._get("/markets/" + requests.utils.quote(epic.strip(), safe=""), "3")
        instrument = data.get("instrument") or {}
        rules = data.get("dealingRules") or {}
        snapshot = data.get("snapshot") or {}

        def value(node) -> float | None:
            return node.get("value") if isinstance(node, dict) else None

        return {
            "epic": epic.strip(),
            "name": instrument.get("name"),
            "currencies": [c.get("code") for c in instrument.get("currencies", []) if isinstance(c, dict)],
            "value_of_one_pip": numero(instrument.get("valueOfOnePip")),
            "margin_factor_pct": numero(instrument.get("marginFactor")) if instrument.get("marginFactorUnit", "PERCENTAGE") == "PERCENTAGE" else None,
            "min_deal_size": numero(value(rules.get("minDealSize"))),
            "max_deal_size": numero(value(rules.get("maxDealSize"))),
            "min_stop_or_profit_distance": numero(value(rules.get("minNormalStopOrLimitDistance"))),
            "market_status": snapshot.get("marketStatus"),
            "bid": numero(snapshot.get("bid")),
            "offer": numero(snapshot.get("offer")),
            "update_time": snapshot.get("updateTimeUTC") or snapshot.get("updateTime"),
        }


def search_check(term: str, env: Mapping[str, str] | None = None, http=None) -> str:
    """Esegue login e ricerca mercati, e restituisce una riga per mercato. Nessun dato di conto."""
    client = IGClient(load_config(env), http=http)
    client.login()
    rows = client.search_markets(term)
    if not rows:
        return f"nessun mercato per '{term}'"
    return "\n".join(f"{r['epic']} | {r['name']} | {r['type']} | {r['expiry']}" for r in rows)


def details_check(epics: list[str], env: Mapping[str, str] | None = None, http=None) -> str:
    """Regole di negoziazione per una lista di epic. Nessun dato di conto."""
    client = IGClient(load_config(env), http=http)
    client.login()
    lines = []
    for epic in epics:
        try:
            d = client.market_details(epic)
        except IGAPIError as exc:
            lines.append(f"{epic} | errore: {exc}")
            continue
        lines.append(" | ".join(f"{k}={v}" for k, v in d.items()))
    return "\n".join(lines)


def balance_check(env: Mapping[str, str] | None = None, http=None) -> str:
    """Saldo dei conti demo: valuta, saldo e disponibile. Nessun identificativo di conto."""
    client = IGClient(load_config(env), http=http)
    client.login()
    rows = []
    for acc in client.accounts():
        bal = acc.get("balance") or {}
        rows.append(f"{acc.get('accountType', '?')} | valuta {acc.get('currency', '?')} | "
                    f"saldo {bal.get('balance')} | disponibile {bal.get('available')} | "
                    f"preferito {acc.get('preferred')}")
    return "\n".join(rows) if rows else "nessun conto"


def run_check(env: Mapping[str, str] | None = None, http=None) -> str:
    """Esegue login e lettura, e restituisce un riepilogo senza credenziali."""
    client = IGClient(load_config(env), http=http)
    client.login()
    return (f"IG demo: login OK, {len(client.accounts())} conti, "
            f"{len(client.positions())} posizioni aperte")


def prices_check(epics: list[str], env: Mapping[str, str] | None = None, http=None) -> str:
    """Prova di sola lettura: barre giornaliere per epic, con il codice d'errore IG se rifiutate."""
    client = IGClient(load_config(env), http=http)
    client.login()
    lines = []
    for epic in epics:
        path = "/prices/" + requests.utils.quote(epic.strip(), safe="") + "/DAY/10"
        try:
            data = client._get(path, "2")
        except IGAPIError as exc:
            lines.append(f"{epic} | errore: {exc}")
            continue
        allowance = (data.get("allowance") or {}).get("remainingAllowance")
        lines.append(f"{epic} | barre={len(data.get('prices') or [])} | allowance residua={allowance}")
    return "\n".join(lines)


ORDER_DIRECTIONS = ("BUY", "SELL")
MAX_DRY_RUN_SIZE = 1.0


def build_order_payload(epic: str, direction: str, size: float, currency: str,
                        stop_distance: float, limit_distance: float) -> dict:
    """Costruisce il corpo di un ordine a mercato per il conto demo, senza inviarlo.

    Un ordine senza stop e senza limite non viene costruito. La quantità è limitata
    a MAX_DRY_RUN_SIZE. Nessuna chiamata di rete. I nomi dei campi seguono la REST
    API IG e vanno confermati sulla documentazione prima di qualunque invio.
    """
    if not epic.strip():
        raise IGConfigError("epic mancante")
    if direction not in ORDER_DIRECTIONS:
        raise IGConfigError("direction deve essere BUY o SELL")
    if not 0 < size <= MAX_DRY_RUN_SIZE:
        raise IGConfigError(f"size fuori limite: deve essere maggiore di 0 e al massimo {MAX_DRY_RUN_SIZE}")
    if not currency.strip():
        raise IGConfigError("valuta mancante")
    if stop_distance <= 0 or limit_distance <= 0:
        raise IGConfigError("stop e limite sono obbligatori e devono essere positivi")
    return {
        "epic": epic.strip(),
        "direction": direction,
        "size": size,
        "orderType": "MARKET",
        "currencyCode": currency.strip().upper(),
        "expiry": "DFB",
        "forceOpen": True,
        "guaranteedStop": False,
        "stopDistance": stop_distance,
        "limitDistance": limit_distance,
    }


if __name__ == "__main__":
    try:
        if len(sys.argv) == 3 and sys.argv[1] == "--search":
            print(search_check(sys.argv[2]))
        elif len(sys.argv) == 2 and sys.argv[1] == "--balance":
            print(balance_check())
        elif len(sys.argv) == 3 and sys.argv[1] == "--details":
            print(details_check([e for e in sys.argv[2].split(",") if e.strip()]))
        elif len(sys.argv) == 3 and sys.argv[1] == "--prices":
            print(prices_check([e for e in sys.argv[2].split(",") if e.strip()]))
        elif len(sys.argv) == 2 and sys.argv[1] == "--transazioni":
            from .ig_exec import transactions_check   # import qui: ig_exec importa questo modulo
            print(transactions_check())
        else:
            print(run_check())
    except (IGConfigError, IGAPIError, requests.RequestException) as exc:
        print(f"IG check fallito: {exc.__class__.__name__}: {exc}", file=sys.stderr)
        sys.exit(1)
