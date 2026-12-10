"""Esportazione del registro IG di Gagarin: righe JSON dallo stato salvato."""
import json

from cfdbot import ig_registro


def test_export_gives_one_json_line_per_registry_entry(tmp_path):
    state = {"ig": {"registro": [{"quando": "2026-12-10T18:00:00+00:00", "tipo": "valutazione",
                                  "mercato": "oro", "direzione": None},
                                 {"quando": "2026-12-10T18:00:00+00:00", "tipo": "ordine",
                                  "mercato": "oro", "esito": "aperta"}]}}
    path = tmp_path / "cfd_state.json"
    path.write_text(json.dumps(state), encoding="utf-8")
    lines = ig_registro.export_lines(path)
    assert [json.loads(line)["tipo"] for line in lines] == ["valutazione", "ordine"]


def test_missing_state_or_registry_exports_nothing(tmp_path):
    assert ig_registro.export_lines(tmp_path / "assente.json") == []
    path = tmp_path / "vuoto.json"
    path.write_text(json.dumps({"ig": {}}), encoding="utf-8")
    assert ig_registro.export_lines(path) == []
