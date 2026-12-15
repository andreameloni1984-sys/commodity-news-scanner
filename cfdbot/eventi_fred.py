"""Date di rilascio degli indicatori USA da FRED: sola lettura, nessun ordine.

Serve a testare la regola di rottura dopo i dati economici. Stampa nomi dei rilasci e date,
mai la chiave né il link con la chiave. Secret richiesto: FRED_API_KEY (chiave gratuita di FRED).
Gli orari non arrivano da FRED: per questi rilasci sono le 8:30 di New York, da verificare nel test.
"""
from __future__ import annotations

import os
import sys

import requests

BASE = "https://api.stlouisfed.org/fred"
# Id dei rilasci FRED: il nome stampato serve a verificare che l'id sia quello giusto.
RILASCI = (50, 10, 46, 9, 53)
INIZIO, FINE = "2024-01-01", "2026-12-31"
TIMEOUT = 30


def _get(http, percorso: str, key: str, **parametri) -> dict:
    resp = http.get(f"{BASE}/{percorso}", params={"api_key": key, "file_type": "json", **parametri},
                    timeout=TIMEOUT)
    if resp.status_code != 200:
        # Solo il codice: il link contiene la chiave e non va stampato.
        raise RuntimeError(f"{percorso}: HTTP {resp.status_code}")
    return resp.json()


def main() -> int:
    key = os.environ.get("FRED_API_KEY", "").strip()
    if not key:
        print("secret FRED_API_KEY mancante")
        return 1
    http = requests.Session()
    for rid in RILASCI:
        try:
            nome = _get(http, "release", key, release_id=rid)["releases"][0]["name"]
            date = _get(http, "release/dates", key, release_id=rid, realtime_start=INIZIO,
                        realtime_end=FINE, include_release_dates_with_no_data="true",
                        sort_order="asc", limit=1000)["release_dates"]
        except (RuntimeError, requests.RequestException, KeyError, IndexError, ValueError) as exc:
            print(f"rilascio {rid}: errore {exc.__class__.__name__}")
            continue
        print(f"RILASCIO {rid} {nome} · {len(date)} date")
        for riga in date:
            print(f"DATA {rid} {riga['date']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
