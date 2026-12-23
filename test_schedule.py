"""The scheduled run happens at 16:30 New York time wherever the Mac is.

launchd only schedules in the host's local time, so it ticks every half hour
and run_daily.sh --scheduled asks markettime whether today's run is due.
"""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

import markettime

ROME = ZoneInfo("Europe/Rome")
NEW_YORK = ZoneInfo("America/New_York")


def due(now, last_run=None):
    return markettime.scheduled_run_due(now, last_run)


def test_rome_1630_is_mid_session_and_not_due():
    assert not due(datetime(2026, 12, 28, 16, 30, tzinfo=ROME))


def test_due_at_1630_new_york_while_the_host_is_in_rome():
    assert not due(datetime(2026, 12, 28, 22, 0, tzinfo=ROME))
    assert due(datetime(2026, 12, 28, 22, 30, tzinfo=ROME))


def test_follows_new_york_when_only_one_side_has_changed_clocks():
    # US DST starts 14 Mar 2027, Italy's 28 Mar: 16:30 ET is 21:30 in Rome.
    assert not due(datetime(2027, 3, 16, 21, 0, tzinfo=ROME))
    assert due(datetime(2027, 3, 16, 21, 30, tzinfo=ROME))


def test_runs_once_per_new_york_day():
    # 02:00 Tuesday in Rome is still Monday evening in New York.
    late = datetime(2026, 12, 29, 2, 0, tzinfo=ROME)
    assert due(late, last_run="2026-12-25")
    assert not due(late, last_run="2026-12-28")


def test_weekends_are_judged_on_the_new_york_day():
    assert due(datetime(2027, 1, 9, 1, 0, tzinfo=ROME))       # Fri 19:00 ET
    assert not due(datetime(2027, 1, 9, 17, 0, tzinfo=NEW_YORK))
    assert not due(datetime(2027, 1, 10, 17, 0, tzinfo=NEW_YORK))


def test_a_naive_time_is_refused():
    with pytest.raises(ValueError):
        due(datetime(2026, 12, 28, 16, 30))
