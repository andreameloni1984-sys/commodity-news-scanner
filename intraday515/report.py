"""Formato del segnale INTRADAY 5–15."""
from __future__ import annotations

from zoneinfo import ZoneInfo

from .risk import position_size

ROME = ZoneInfo("Europe/Rome")
_NAMES = {"trend_15m": "Trend 15m", "vwap": "VWAP", "ema_5m": "EMA 9/21 5m", "rsi": "RSI",
          "ritracciamento": "Ritracciamento", "candela_conferma": "Candela di conferma"}


def _fmt(x, dec):
    return f"{x:,.{dec}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def format_signal(s, risk_params, demo: bool = True) -> str:
    i, v, dec = s.instrument, s.values, s.instrument.decimals
    long = s.direction == "LONG"
    qty = position_size(risk_params.capital, risk_params.risk_pct, s.risk, i)
    order = ("BUY STOP" if long else "SELL STOP") if s.entry_status == "IN_ATTESA" else "ATTIVATO (non inseguire)"
    trend = "Rialzista" if long else "Ribassista"
    rr = (s.tp2 - s.entry) / (s.entry - s.stop) if long else (s.entry - s.tp2) / (s.stop - s.entry)
    lines = [
        "INTRADAY 5–15" + ("  [CONTO DEMO]" if demo else ""),
        "",
        f"{i.name} {s.direction}  —  {s.grade} {s.score}/100",
        "",
        f"Ingresso        {_fmt(s.entry, dec)}  ({order})",
        f"Stop Loss       {_fmt(s.stop, dec)}",
        f"Take Profit 1   {_fmt(s.tp1, dec)}  (1,5R)",
        f"Take Profit 2   {_fmt(s.tp2, dec)}  (2R)",
        f"Rischio         {_fmt(s.risk, dec)} punti  |  R/R max 1:{_fmt(rr, 1)}",
        ("Quantità        " + (f"{_fmt(qty, 2)}  (valore punto {i.point_value:g})" if qty is not None
                                 else "imposta il valore punto del broker in --config")),
        f"Rischio max     {_fmt(risk_params.capital * risk_params.risk_pct / 100, 2)}  "
        f"({_fmt(risk_params.risk_pct, 2)}% di {_fmt(risk_params.capital, 0)})",
        "",
        f"Trend 15m       {trend}",
        f"VWAP            {'Confermata' if s.conditions['vwap'] else 'Non confermata'}  ({_fmt(v['vwap'], dec)})",
        f"RSI             {v['rsi']:.0f}",
        f"ATR 5m          {_fmt(v['atr'], dec)}",
        f"Punteggio       {s.score}/100",
        "Durata prevista 5–15 minuti",
        "",
        f"Conferma candela 5m chiusa alle {s.time.astimezone(ROME):%H:%M}; ordine valido fino alle "
        f"{s.valid_until.astimezone(ROME):%H:%M} (ora italiana).",
        f"Motivazione: trend {trend.lower()} sul 15m, ritracciamento su {v.get('pullback_level') or 'EMA/VWAP'} "
        "e ripartenza confermata.",
        "Gestione: chiudi se entro 15 minuti non sviluppa il movimento o se compare un'invalidazione. "
        "Mai allargare lo stop.",
        "Punteggio = qualità tecnica, non probabilità di vincita. Strategia sperimentale, non consulenza.",
    ]
    return "\n".join(lines)


def format_row(s) -> str:
    missing = [n for k, n in _NAMES.items() if not s.conditions.get(k)]
    why = "; ".join(s.rejections) or (("manca: " + ", ".join(missing)) if missing else s.entry_status.lower())
    return f"{s.instrument.name:<14} {s.direction:<8} {s.score:>3}/100  {why}"
