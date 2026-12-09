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


class IGConfigError(RuntimeError):
    """Configurazione mancante o ambiente non ammesso."""


class IGAPIError(RuntimeError):
    """Risposta IG non valida. Il messaggio non contiene credenziali."""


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
            raise IGAPIError(f"{path}: HTTP {resp.status_code}")
        return resp.json()

    def accounts(self) -> list:
        return self._get("/accounts", "1").get("accounts", [])

    def positions(self) -> list:
        return self._get("/positions", "2").get("positions", [])


def run_check(env: Mapping[str, str] | None = None, http=None) -> str:
    """Esegue login e lettura, e restituisce un riepilogo senza credenziali."""
    client = IGClient(load_config(env), http=http)
    client.login()
    return (f"IG demo: login OK, {len(client.accounts())} conti, "
            f"{len(client.positions())} posizioni aperte")


if __name__ == "__main__":
    try:
        print(run_check())
    except (IGConfigError, IGAPIError, requests.RequestException) as exc:
        print(f"IG check fallito: {exc.__class__.__name__}: {exc}", file=sys.stderr)
        sys.exit(1)
