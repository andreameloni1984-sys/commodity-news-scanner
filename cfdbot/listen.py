"""Ascolto dei comandi Telegram di Gagarin (eseguito ogni 5 minuti da GitHub Actions).

    python -m cfdbot.listen

Risponde SOLO alla chat configurata (TELEGRAM_CHAT_ID) e solo ai comandi «analizza …».
Non tocca i segnali né lo stato del bot: se qualcosa va storto, Gagarin continua come prima.
* Gli aggiornamenti vengono confermati a Telegram (offset), quindi ogni messaggio riceve una sola risposta.
* Messaggi più vecchi di 30 minuti vengono saltati (niente risposte a domande ormai superate).
* Se il bot ha un webhook attivo, Telegram rifiuta l'ascolto (409): si esce senza cambiare niente.
"""
from __future__ import annotations

import logging
import os
import time
from datetime import datetime, timedelta, timezone

import requests

from . import analyze, notify
from .data import DataError, fetch

log = logging.getLogger("cfdbot.listen")
MAX_AGE = timedelta(minutes=30)
# Vecchio servizio Render sospeso il 3/12/2026: il suo webhook rubava i comandi. Solo questo viene scollegato.
OLD_WEBHOOK_HOSTS = {"soyuz-gagarin-telegram-v2.onrender.com", "soyuz-gagarin-telegram.onrender.com"}


def _api(method: str, **params) -> dict:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    r = requests.post(f"https://api.telegram.org/bot{token}/{method}", json=params,
                      timeout=params.get("timeout", 0) + 15)
    if r.status_code == 409:
        raise RuntimeError("409: un webhook o un altro ascolto usa già questo bot")
    r.raise_for_status()
    return r.json()


def _log_webhook() -> bool:
    """Diagnosi del 409 (solo il dominio, mai l'indirizzo completo). Scollega il webhook se è il vecchio
    servizio Render; restituisce True se l'ascolto può ripartire."""
    try:
        info = _api("getWebhookInfo").get("result", {})
    except (RuntimeError, requests.RequestException) as exc:
        log.warning("getWebhookInfo non disponibile: %s", type(exc).__name__)
        return False
    from urllib.parse import urlsplit
    host = urlsplit(info.get("url", "")).hostname or ""
    log.warning("Webhook attivo verso %s · messaggi in attesa %s · ultimo errore: %s",
                host or "(nessuno)", info.get("pending_update_count"), info.get("last_error_message") or "nessuno")
    if host in OLD_WEBHOOK_HOSTS:
        try:
            _api("deleteWebhook", drop_pending_updates=False)
            log.warning("Webhook del vecchio servizio Render scollegato: ora i comandi arrivano qui")
            return True
        except (RuntimeError, requests.RequestException) as exc:
            log.warning("deleteWebhook fallito: %s", type(exc).__name__)
    return False


def _num(name: str) -> float | None:
    try:
        v = float(os.getenv(name, "").replace(",", "."))
        return v if v > 0 else None
    except ValueError:
        return None


def handle_updates(updates: list[dict], chat_id: str, now: datetime, reply, **kw) -> int:
    """Risponde ai comandi validi; restituisce quanti messaggi ha gestito."""
    handled = 0
    for u in updates:
        msg = u.get("message") or u.get("edited_message") or {}
        if str(msg.get("chat", {}).get("id")) != str(chat_id):
            continue
        sent = datetime.fromtimestamp(msg.get("date", 0), timezone.utc)
        if now - sent > MAX_AGE:
            continue
        text = analyze.answer(msg.get("text", ""), now=now, **kw)
        if text:
            reply(text)
            handled += 1
    return handled


def run(listen_seconds: int, poll_timeout: int = 25) -> int:
    chat = os.getenv("TELEGRAM_CHAT_ID", "")
    if not (os.getenv("TELEGRAM_BOT_TOKEN") and chat):
        print("Telegram non configurato: niente ascolto.")
        return 0
    eurusd = None
    try:
        eurusd = fetch("EURUSD=X", range_="5d", interval="1d").last_price
    except DataError:
        pass
    kw = {"account": _num("ACCOUNT_SIZE"), "risk_pct": _num("RISK_PCT") or 1.0, "eurusd": eurusd}
    deadline = time.monotonic() + listen_seconds
    offset = None
    total = 0
    while True:
        left = int(deadline - time.monotonic())
        params = {"timeout": max(0, min(poll_timeout, left)), "allowed_updates": ["message", "edited_message"]}
        if offset is not None:
            params["offset"] = offset
        try:
            updates = _api("getUpdates", **params).get("result", [])
        except RuntimeError as exc:
            log.warning("Ascolto non possibile: %s", exc)
            if _log_webhook():
                continue
            return 0
        except requests.RequestException as exc:
            log.warning("Telegram non risponde: %s", type(exc).__name__)
            updates = []
        if updates:
            offset = updates[-1]["update_id"] + 1
            total += handle_updates(updates, chat, datetime.now(timezone.utc), notify.send, **kw)
        if left <= 0:
            break
    if offset is not None:   # conferma gli ultimi messaggi letti
        try:
            _api("getUpdates", offset=offset, timeout=0)
        except (RuntimeError, requests.RequestException):
            pass
    log.info("Comandi gestiti: %d", total)
    return total


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    run(int(os.getenv("LISTEN_SECONDS", "240")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
