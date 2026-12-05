from datetime import datetime, timedelta, timezone

from cfdbot import briefing

ROME = briefing.ROME


def _closed(when, r):
    return {"status": "chiusa", "opened_at": (when - timedelta(days=2)).isoformat(),
            "closed_at": when.isoformat(), "R_net": r}


NOV_START = datetime(2026, 11, 1, tzinfo=ROME)
DEC_START = datetime(2026, 12, 1, tzinfo=ROME)


def test_monthly_report_counts_only_trades_closed_in_the_month():
    recs = [_closed(datetime(2026, 11, 3, 12, tzinfo=timezone.utc), 1.0),
            _closed(datetime(2026, 11, 20, 12, tzinfo=timezone.utc), -1.0),
            _closed(datetime(2026, 12, 2, 12, tzinfo=timezone.utc), 5.0),
            {"status": "aperta", "opened_at": datetime(2026, 11, 5, tzinfo=timezone.utc).isoformat()}]
    assert briefing.monthly_lines(recs, NOV_START, DEC_START) == [
        "📊 Rapporto mensile novembre 2026: 2 aperture chiuse, vittorie 1/2, R netto medio +0,00, "
        "IC 95% [-1,96; +1,96]",
        "Per una conclusione servono almeno 100 aperture: finora 2."]


def test_monthly_report_without_closed_trades_says_so_and_skips_the_interval():
    assert briefing.monthly_lines([], NOV_START, DEC_START) == [
        "📊 Rapporto mensile novembre 2026: nessuna apertura chiusa nel mese."]
    one = [_closed(datetime(2026, 11, 3, 12, tzinfo=timezone.utc), 0.5)]
    assert briefing.monthly_lines(one, NOV_START, DEC_START)[0] == (
        "📊 Rapporto mensile novembre 2026: 1 apertura chiusa, vittorie 1/1, R netto medio +0,50")


def test_monthly_report_is_sent_once_at_the_first_brief_of_the_next_month():
    st = {"aperture": [_closed(datetime(2026, 11, 3, 12, tzinfo=timezone.utc), 1.0),
                       _closed(datetime(2026, 11, 20, 12, tzinfo=timezone.utc), -1.0)]}
    local = datetime(2026, 12, 7, 9, 0, tzinfo=ROME)
    first = briefing._monthly_once(st, local)
    assert first[0].startswith("📊 Rapporto mensile novembre 2026")
    assert st["monthly_for"] == "2026-11"
    assert briefing._monthly_once(st, local + timedelta(days=1)) == []


def test_monthly_report_is_not_sent_for_a_month_before_the_measurement_started():
    # misura iniziata a gennaio 2027: il rapporto di dicembre 2026 non esce
    st = {"aperture": [_closed(datetime(2027, 1, 6, 12, tzinfo=timezone.utc), 1.0)]}
    local = datetime(2027, 1, 4, 9, 0, tzinfo=ROME)
    assert briefing._monthly_once(st, local) == []
    assert st["monthly_for"] == "2026-12"
