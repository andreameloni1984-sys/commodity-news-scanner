"""Isolamento dei test: non devono scrivere nei dati veri del bot (cartella data/).

Prima alcuni test lasciavano eventi finti in data/news_event_journal.jsonl, che poi
finivano nei file non tracciati del repo.
"""
import pytest


@pytest.fixture(autouse=True)
def _isolated_news_paths(tmp_path, monkeypatch):
    journal = tmp_path / "news_event_journal.jsonl"
    state = tmp_path / "news_monitor_state.json"
    monkeypatch.setenv("GAGARIN_NEWS_JOURNAL_PATH", str(journal))
    monkeypatch.setenv("GAGARIN_NEWS_STATE_PATH", str(state))
    try:
        import telegram.news_monitor as monitor
    except Exception:  # modulo opzionale: se manca una dipendenza, il test gestisce il caso da sé
        return
    monkeypatch.setattr(monitor, "JOURNAL_PATH", journal)
    monkeypatch.setattr(monitor, "STATE_PATH", state)
