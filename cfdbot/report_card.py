"""Pagellino del bot CFD: risultati dal vivo dei segnali (non del backtest).

Ogni segnale viene seguito fino a target, stop o scadenza (5 giorni) sui livelli
indicati nel messaggio; il risultato è in R (1R = rischio del segnale).
"""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .instruments import BY_KEY

ROME = ZoneInfo("Europe/Rome")
REPORT_WEEKDAY = 5      # sabato
REPORT_HOUR = 9


def _line(rows: list[dict]) -> str:
    if not rows:
        return "nessun segnale chiuso"
    wins = sum(1 for r in rows if r["r"] > 0)
    total = sum(r["r"] for r in rows)
    return f"{len(rows)} chiusi · vincenti {wins}/{len(rows)} ({wins / len(rows):.0%}) · totale {total:+.1f}R · media {total / len(rows):+.2f}R"


def build(st: dict, now: datetime) -> str:
    closed = st.get("closed", [])
    week_ago = now - timedelta(days=7)
    week = [c for c in closed if datetime.fromisoformat(c.get("closed_at", "1970-01-01T00:00:00+00:00")) >= week_ago]
    lines = ["📊 PAGELLINO GAGARIN (bot CFD) — risultati dal vivo", ""]
    lines.append("Ultimi 7 giorni: " + _line(week))
    for c in week[-8:]:
        name = BY_KEY[c["key"]].name if c.get("key") in BY_KEY else c.get("key", "?")
        lines.append(f"• {name} {c['direction']} → {c['exit_reason']} {c['r']:+.2f}R")
    lines += ["", "Da quando è attivo: " + _line(closed)]
    by_inst: dict[str, list[dict]] = {}
    for c in closed:
        by_inst.setdefault(c.get("key", "?"), []).append(c)
    for key, rows in sorted(by_inst.items()):
        name = BY_KEY[key].name if key in BY_KEY else key
        lines.append(f"• {name}: {_line(rows)}")
    obs = [c for c in closed if c.get("observation")]
    if obs:
        lines.append(f"• 🔬 Argento ed Eni (in osservazione): {_line(obs)}")
    verdicts: dict[str, list[dict]] = {}
    for c in closed:
        v = (c.get("sputnik") or {}).get("trump")
        if v:
            verdicts.setdefault(v, []).append(c)
    if verdicts:
        lines += ["", "Con il contesto Trump di Sputnik:"]
        for v in ("favore", "contro", "misto", "neutro", "n.d."):
            if v in verdicts:
                lines.append(f"• Trump {v}: {_line(verdicts[v])}")
    both = [c for c in closed if "r_tp1" in c]
    if both:
        lines += ["", "Take profit 1 (prudente) contro take profit 2 (del bot), sugli stessi segnali:",
                  f"• TP1: totale {sum(c['r_tp1'] for c in both):+.1f}R · "
                  f"TP2: totale {sum(c['r'] for c in both):+.1f}R ({len(both)} segnali)"]
    tr = [c for c in closed if "r_trail" in c]
    if tr:
        lines += ["", "Stop mobile (3 ATR) contro take profit fisso (2 ATR), sugli stessi segnali:",
                  f"• Stop mobile: totale {sum(c['r_trail'] for c in tr):+.1f}R · "
                  f"Take profit fisso: totale {sum(c['r'] for c in tr):+.1f}R ({len(tr)} segnali)"]
    run = [c for c in closed if "r_run" in c]
    run_open = sum(1 for c in closed if c.get("run_pending"))
    if run or run_open:
        lines += ["", "🔬 «Lascia correre» (in osservazione): senza take profit, stop mobile 4 ATR, fino a 20 giorni"]
        if run:
            lines.append(f"• Lascia correre: {_line([{'r': c['r_run']} for c in run])}")
            lines.append(f"• Regole attuali, stessi segnali: {_line(run)}")
        if run_open:
            lines.append(f"• Ancora in corso: {run_open}")
        lines.append("Atteso dal test 10 anni: ~39% vincenti ma circa il doppio dei R. Si decide dopo 2-3 mesi.")
    rb = st.get("rebound") or {}
    rb_closed = rb.get("closed") or []
    if rb_closed or rb.get("open"):
        rb_week = [c for c in rb_closed
                   if datetime.fromisoformat(c.get("closed_at", "1970-01-01T00:00:00+00:00")) >= week_ago]
        lines += ["", "🔄 Rimbalzo indici (in osservazione)",
                  "Ultimi 7 giorni: " + _line(rb_week), "Da quando è attivo: " + _line(rb_closed),
                  f"Aperte: {len(rb.get('open') or {})} · atteso dal test: ~67% vincenti"]
    cr = st.get("crypto") or {}
    cr_closed = cr.get("closed") or []
    if cr_closed or cr.get("open"):
        cr_week = [c for c in cr_closed
                   if datetime.fromisoformat(c.get("closed_at", "1970-01-01T00:00:00+00:00")) >= week_ago]
        lines += ["", "🪙 Cripto (Bitcoin ed Ethereum: LONG sezione Cripto, SHORT con CFD — in osservazione)",
                  "Ultimi 7 giorni: " + _line(cr_week), "Da quando è attivo: " + _line(cr_closed),
                  f"Aperte: {len(cr.get('open') or {})} · atteso dal test: ~56% vincenti, ~+0,2R a operazione"]
        for d in ("LONG", "SHORT"):
            rows = [c for c in cr_closed if c.get("direction", "LONG") == d]
            if rows:
                lines.append(f"• {d}: {_line(rows)}")
        crash = [c for c in cr_closed if c.get("after_crash") is not None]
        if crash:
            lines.append(f"• Dopo un grande crollo (⚠️): {_line(crash)} · altri: "
                         f"{_line([c for c in cr_closed if c.get('after_crash') is None])}")
    ic = [c for c in ((st.get("ict") or {}).get("closed") or []) if c.get("result") not in ("non entrato", "scappato senza ritorno")]
    if ic:
        ic_week = [c for c in ic if datetime.fromisoformat(c.get("closed_at", "1970-01-01T00:00:00+00:00")) >= week_ago]
        lines += ["", "🔍 Modello ICT (in osservazione, contati anche quelli non segnalati per ritardo dei dati)",
                  "Ultimi 7 giorni: " + _line(ic_week), "Da quando è attivo: " + _line(ic)]
        with_t = [c for c in ic if c.get("trend") == c.get("side")]
        against = [c for c in ic if c.get("trend") == -c.get("side", 0)]
        news = [c for c in ic if c.get("news")]
        for label, rows in (("a favore del trend", with_t), ("contro il trend", against), ("con dato USA alla rottura", news)):
            if rows:
                lines.append(f"• {label}: {_line(rows)}")
    open_now = st.get("open", {})
    lines += ["", f"Posizioni ancora aperte: {len(open_now)}"]
    errors = st.get("errors", {})
    if errors:
        lines.append("Problemi tecnici registrati: " + ", ".join(f"{k} {v}" for k, v in sorted(errors.items())))
    else:
        lines.append("Problemi tecnici registrati: nessuno")
    lines += ["", "Confronto con il backtest: non disponibile per l'ICT (nessun test di lungo periodo). "
              "Servono almeno 30 segnali chiusi per un giudizio affidabile."]
    return "\n".join(lines)


def due(st: dict, now: datetime) -> bool:
    local = now.astimezone(ROME)
    week_id = f"{local.isocalendar().year}-W{local.isocalendar().week:02d}"
    return local.weekday() == REPORT_WEEKDAY and local.hour >= REPORT_HOUR and st.get("last_report_week") != week_id


def mark_sent(st: dict, now: datetime) -> None:
    local = now.astimezone(ROME)
    st["last_report_week"] = f"{local.isocalendar().year}-W{local.isocalendar().week:02d}"
