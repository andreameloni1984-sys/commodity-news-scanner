"""Esporta il registro IG di Gagarin (JSON Lines) dallo stato salvato del bot.

Uso: python -m cfdbot.ig_registro [percorso_stato] > ig_registro.jsonl
Solo lettura: non tocca lo stato né il conto IG.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def export_lines(state_path) -> list[str]:
    path = Path(state_path)
    if not path.exists():
        return []
    state = json.loads(path.read_text(encoding="utf-8"))
    registro = list((state.get("ig") or {}).get("registro") or [])
    registro += list((state.get("giorno") or {}).get("registro") or [])   # day trade, solo registrazione
    registro += list((state.get("weekend") or {}).get("registro") or [])  # weekend IG, solo registrazione
    registro += list((state.get("orario") or {}).get("registro") or [])   # oro e Nasdaq orari, solo registrazione
    return [json.dumps(riga, ensure_ascii=False) for riga in registro]


if __name__ == "__main__":
    percorso = sys.argv[1] if len(sys.argv) > 1 else os.getenv("STATE_PATH", "data/cfd_state.json")
    for riga in export_lines(percorso):
        print(riga)
