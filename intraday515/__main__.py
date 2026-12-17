"""INTRADAY 5–15 — riga di comando.

  python -m intraday515 scan [--telegram]          scansione ora (max 3 opportunità)
  python -m intraday515 backtest [--csv FILE]      backtest sugli ultimi 60 giorni (5m/15m)
  python -m intraday515 stato                      operazioni e limiti di oggi
  python -m intraday515 apri KEY LONG|SHORT        registra un'operazione presa a mano
  python -m intraday515 chiudi KEY RISULTATO_R     registra l'esito (es. 1.5, -1, 0.3)

Opzioni comuni: --config FILE.json (parametri, costi, valore punto), --state FILE.json
"""
from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import sys
from datetime import datetime, timezone

from . import data as data_mod
from . import report, risk
from .backtest import run as run_backtest
from .config import load_overrides
from .scanner import scan

DEFAULT_STATE = os.getenv("INTRADAY515_STATE", "data/intraday515_state.json")


def _scan(args, settings) -> int:
    now = datetime.now(timezone.utc)
    state = risk.load(args.state, now)
    res = scan(settings, state, now)
    out = []
    if res.blocked_reason:
        out.append(f"Nessuna nuova operazione: {res.blocked_reason}.")
    if not res.calendar_ok:
        out.append("ATTENZIONE: calendario macro non raggiungibile, controlla le notizie a mano.")
    for s in res.signals:
        out.append(report.format_signal(s, settings.risk, settings.demo_mode))
        out.append("-" * 60)
    if not res.signals:
        out.append(f"INTRADAY 5–15 — {now.astimezone(risk.ROME):%d/%m %H:%M}: nessuna opportunità valida. "
                   "Nessun obbligo di operare.")
    if args.verbose or not res.signals:
        if res.observations:
            out.append("\nIn osservazione (≥65 ma non operabili):")
            out += ["  " + report.format_row(s) for s in res.observations[:5]]
        if args.verbose:
            out.append("\nScartati:")
            out += ["  " + report.format_row(s) for s in res.discarded]
        for k, e in res.errors.items():
            out.append(f"  {k}: dati non disponibili ({e})")
    text = "\n".join(out)
    print(text)
    if args.telegram and res.signals:
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        from cfdbot import notify  # riusa il canale Telegram esistente
        for s in res.signals:
            notify.send(report.format_signal(s, settings.risk, settings.demo_mode))
    return 0


def _backtest(args, settings) -> int:
    history = {}
    for inst in settings.universe:
        try:
            history[inst.key] = {
                "15m": data_mod.fetch(inst.yahoo, "15m", "60d"),
                "5m": data_mod.fetch(inst.yahoo, "5m", "60d"),
            }
        except data_mod.DataError as exc:
            print(f"{inst.key}: {exc}", file=sys.stderr)
    res = run_backtest(settings, history)
    for section in ("tutti_i_segnali", "portafoglio_con_limiti"):
        print(f"\n== {section}\n{json.dumps(res[section], ensure_ascii=False)}")
    for section in ("per_famiglia", "per_strumento", "per_fascia_oraria", "per_punteggio"):
        print(f"\n== {section}")
        for k, v in res[section].items():
            print(f"  {k:<16} {json.dumps(v, ensure_ascii=False)}")
    if args.csv:
        with open(args.csv, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["strumento", "direzione", "punteggio", "ingresso_utc", "uscita_utc", "R_netto", "R_lordo", "uscita"])
            for t in res["trades"]:
                w.writerow([t.key, t.direction, t.score, t.fill_time.isoformat(), t.exit_time.isoformat(),
                            round(t.r, 3), round(t.gross_r, 3), t.exit_reason])
        print(f"\nOperazioni salvate in {args.csv}")
    print("\nNota: con meno di 100–200 operazioni per famiglia i numeri non sono statisticamente affidabili.")
    return 0


def _state(args, settings) -> int:
    now = datetime.now(timezone.utc)
    st = risk.load(args.state, now)
    ok, why = risk.can_open(st, settings.risk)
    print(f"Giorno {st.day}: {len(st.trades)}/{settings.risk.max_trades_per_day} operazioni, "
          f"P&L {st.pnl_pct:+.2f}%, perdite consecutive {st.consecutive_losses}, "
          f"aperte {len(st.open_trades)}. Nuove operazioni: {'sì' if ok else 'no — ' + why}")
    for t in st.trades:
        print(f"  {t.opened[11:16]} {t.key} {t.direction} " + ("APERTA" if t.result_r is None else f"{t.result_r:+.2f}R"))
    return 0


def _open(args, settings) -> int:
    now = datetime.now(timezone.utc)
    st = risk.load(args.state, now)
    inst = settings.instrument(args.key)
    ok, why = risk.can_open(st, settings.risk, inst, args.direction.upper())
    if not ok:
        print(f"Operazione NON consentita: {why}")
        return 1
    st.trades.append(risk.Trade(inst.key, args.direction.upper(), inst.corr_group, now.isoformat()))
    risk.save(args.state, st)
    print(f"Registrata {inst.name} {args.direction.upper()}. Uscita a tempo: 15 minuti.")
    return 0


def _close(args, settings) -> int:
    now = datetime.now(timezone.utc)
    st = risk.load(args.state, now)
    for t in st.open_trades:
        if t.key == args.key:
            t.result_r = args.result_r
            t.pnl_pct = args.result_r * settings.risk.risk_pct
            risk.save(args.state, st)
            return _state(args, settings)
    print(f"Nessuna posizione aperta su {args.key}")
    return 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="intraday515", description="INTRADAY 5–15 (demo)")
    ap.add_argument("--config", default=os.getenv("INTRADAY515_CONFIG"))
    ap.add_argument("--state", default=DEFAULT_STATE)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sc = sub.add_parser("scan")
    sc.add_argument("--telegram", action="store_true")
    sc.add_argument("-v", "--verbose", action="store_true")
    bt = sub.add_parser("backtest")
    bt.add_argument("--csv")
    sub.add_parser("stato")
    op = sub.add_parser("apri")
    op.add_argument("key")
    op.add_argument("direction", choices=["LONG", "SHORT", "long", "short"])
    cl = sub.add_parser("chiudi")
    cl.add_argument("key")
    cl.add_argument("result_r", type=float)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    settings = load_overrides(args.config)
    return {"scan": _scan, "backtest": _backtest, "stato": _state, "apri": _open, "chiudi": _close}[args.cmd](args, settings)


if __name__ == "__main__":
    raise SystemExit(main())
