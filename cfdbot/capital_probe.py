"""Prova di sola lettura dell'API Capital.com (conto reale): login, ricerca mercati, candele.

Non apre né chiude ordini. Non stampa token, identificativi di conto né credenziali.
Gli endpoint sono quelli di Capital.com come li ricordo: la prova serve a verificarli.
Secret richiesti: CAPITAL_API_KEY, CAPITAL_IDENTIFIER (email di accesso), CAPITAL_PASSWORD (password API).
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone

import requests

BASE = "https://api-capital.backend-capital.com/api/v1"   # conto reale: solo login e letture, nessun ordine
TERMS = ["Gold", "Oil - US Crude", "Brent", "US 500", "US Tech 100"]
TIMEOUT = 20


def _errore(resp) -> str:
    """Solo il codice d'errore dell'API, mai il corpo della risposta."""
    try:
        codice = resp.json().get("errorCode")
    except ValueError:
        codice = None
    return f"   errore: {codice or 'non indicato'}"


def _mid(node) -> float | None:
    if not isinstance(node, dict) or node.get("bid") is None or node.get("ask") is None:
        return None
    return (float(node["bid"]) + float(node["ask"])) / 2


def login(http, key: str, identifier: str, password: str):
    resp = http.post(f"{BASE}/session", json={"identifier": identifier, "password": password,
                                               "encryptedPassword": False},
                     headers={"X-CAP-API-KEY": key, "Content-Type": "application/json"}, timeout=TIMEOUT)
    print(f"login: HTTP {resp.status_code}")
    if resp.status_code != 200:
        print(_errore(resp))
        return None
    cst, token = resp.headers.get("CST"), resp.headers.get("X-SECURITY-TOKEN")
    print(f"   token ricevuti: CST {'sì' if cst else 'no'}, X-SECURITY-TOKEN {'sì' if token else 'no'}")
    return {"X-CAP-API-KEY": key, "CST": cst or "", "X-SECURITY-TOKEN": token or ""}


def cerca(http, headers: dict, termine: str) -> list[dict]:
    resp = http.get(f"{BASE}/markets", params={"searchTerm": termine}, headers=headers, timeout=TIMEOUT)
    print(f"ricerca '{termine}': HTTP {resp.status_code}")
    if resp.status_code != 200:
        print(_errore(resp))
        return []
    mercati = resp.json().get("markets", [])
    for m in mercati[:5]:
        print(f"   {m.get('epic')} | {m.get('instrumentName')} | {m.get('instrumentType')}")
    return mercati


def quotazione(http, headers: dict, epic: str) -> None:
    """Bid e offer in questo momento, per confronto con IG nello stesso controllo."""
    resp = http.get(f"{BASE}/markets/{epic}", headers=headers, timeout=TIMEOUT)
    print(f"quotazione {epic}: HTTP {resp.status_code}")
    if resp.status_code != 200:
        print(_errore(resp))
        return
    snap = resp.json().get("snapshot") or {}
    print(f"   bid {snap.get('bid')} · offer {snap.get('offer')} · ora {snap.get('updateTime')}")


def candele(http, headers: dict, epic: str, risoluzione: str, quante: int) -> None:
    resp = http.get(f"{BASE}/prices/{epic}", params={"resolution": risoluzione, "max": quante},
                    headers=headers, timeout=TIMEOUT)
    print(f"candele {epic} {risoluzione} x{quante}: HTTP {resp.status_code}")
    if resp.status_code != 200:
        print(_errore(resp))
        return
    dati = resp.json()
    prezzi = dati.get("prices", [])
    print(f"   barre: {len(prezzi)}")
    if prezzi:
        print(f"   prima: {prezzi[0].get('snapshotTimeUTC')} · ultima: {prezzi[-1].get('snapshotTimeUTC')}")
        print(f"   ultima chiusura (punto medio): {_mid(prezzi[-1].get('closePrice'))}")
    print(f"   campi di metadata: {sorted((dati.get('metadata') or {}).keys())}")


def main() -> int:
    key = os.environ.get("CAPITAL_API_KEY", "").strip()
    identifier = os.environ.get("CAPITAL_IDENTIFIER", "").strip()
    password = os.environ.get("CAPITAL_PASSWORD", "").strip()
    mancanti = [nome for nome, valore in (("CAPITAL_API_KEY", key), ("CAPITAL_IDENTIFIER", identifier),
                                          ("CAPITAL_PASSWORD", password)) if not valore]
    if mancanti:
        print(f"secret mancanti: {', '.join(mancanti)}")
        return 1
    http = requests.Session()
    headers = login(http, key, identifier, password)
    if headers is None:
        return 1
    for termine in TERMS:
        mercati = cerca(http, headers, termine)
        if mercati and mercati[0].get("epic"):
            epic = mercati[0]["epic"]
            quotazione(http, headers, epic)
            candele(http, headers, epic, "HOUR", 24)
            candele(http, headers, epic, "DAY", 30)
    # Stessa funzione che usa il bot per le barre giornaliere (data.fetch).
    from . import data
    for simbolo in ("GC=F", "CL=F", "BZ=F", "^GSPC", "^NDX"):
        try:
            barre = data._capital(simbolo, "2y", "1d", requests.Session())
        except Exception as exc:
            print(f"barre {simbolo}: errore {type(exc).__name__}")
            continue
        if barre is None:
            print(f"barre {simbolo}: nessuna")
        else:
            print(f"barre {simbolo}: {len(barre.close)} giornaliere, ultima chiusura {barre.close[-1]:.2f}")
    # Finestra di minuti con from e to (serve al registro delle previsioni di Stella).
    fine = datetime.now(timezone.utc)
    inizio = fine - timedelta(minutes=90)
    resp = requests.Session().get(f"{BASE}/prices/GOLD", params={
        "resolution": "MINUTE", "max": 200, "from": inizio.strftime("%Y-%m-%dT%H:%M:%S"),
        "to": fine.strftime("%Y-%m-%dT%H:%M:%S")}, headers=headers, timeout=TIMEOUT)
    print(f"minuti GOLD ultimi 90 minuti: HTTP {resp.status_code}")
    if resp.status_code == 200:
        print(f"   barre: {len(resp.json().get('prices', []))}")
    else:
        print(_errore(resp))
    return 0


if __name__ == "__main__":
    sys.exit(main())
