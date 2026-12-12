from dataclasses import FrozenInstanceError
from datetime import date, datetime, timedelta
from unittest.mock import Mock

import pytest

from ghstreak import ContributionHistory, Streak, analyze_streaks, calculate_streaks, normalize_days
from ghstreak.streak import get_contributions, main

TODAY = date(2026, 12, 11)
DAY = timedelta(days=1)


def test_streak_is_inclusive_frozen_and_requires_ordered_dates():
    streak = Streak(TODAY - DAY, TODAY)
    assert streak.length == 2
    with pytest.raises(FrozenInstanceError):
        streak.end = TODAY - DAY
    with pytest.raises(ValueError, match="start"):
        Streak(TODAY, TODAY - DAY)


@pytest.mark.parametrize(
    ("daily", "current", "previous", "longest", "at_risk"),
    [
        ([], 0, 0, 0, False),
        ([0, 0, 0], 0, 0, 0, False),
        ([1, 2, 3], 3, 0, 3, False),
        ([0, 0, 1], 1, 0, 1, False),
        ([2, 1, 0], 2, 0, 2, True),
        ([1, 0, 0], 0, 1, 1, False),
        ([1, 0, 1], 1, 1, 1, False),
        ([1, 1, 0, 1, 1, 1], 3, 2, 3, False),
        ([0, 1, 1, 0, 1], 1, 2, 2, False),
        ([0, 0, 1, 1, 0], 2, 0, 2, True),
        ([1, 0, 0, 1, 1], 2, 1, 2, False),
    ],
)
def test_calendar_patterns(daily, current, previous, longest, at_risk):
    counts = {TODAY - DAY * (len(daily) - 1 - index): count for index, count in enumerate(daily)}
    stats = calculate_streaks(counts, today=TODAY)

    assert (stats.current.length if stats.current else 0) == current
    assert (stats.previous.length if stats.previous else 0) == previous
    assert (stats.longest.length if stats.longest else 0) == longest
    assert stats.at_risk == at_risk
    assert stats.total_contributions == sum(daily)
    assert stats.active_days == sum(count > 0 for count in daily)
    assert stats.window_start == min(counts, default=None)
    assert stats.window_end == TODAY
    assert stats.history_complete
    assert not stats.current_truncated
    assert not stats.previous_truncated


def test_missing_dates_split_runs_and_longest_ties_favor_the_latest():
    counts = {TODAY: 1, TODAY - DAY: 4, TODAY - 3 * DAY: 2, TODAY - 4 * DAY: 3}
    stats = calculate_streaks(counts, today=TODAY)

    assert stats.current == stats.longest == Streak(TODAY - DAY, TODAY)
    assert stats.previous == Streak(TODAY - 4 * DAY, TODAY - 3 * DAY)


def test_missing_today_has_grace_but_missing_yesterday_ends_streak():
    counts = {TODAY - DAY: 1}
    grace = calculate_streaks(counts, today=TODAY)
    broken = calculate_streaks(counts, today=TODAY + DAY)

    assert grace.current == Streak(TODAY - DAY, TODAY - DAY)
    assert grace.at_risk
    assert broken.current is None
    assert broken.previous == grace.current
    assert not broken.at_risk


def test_leap_day_is_adjacent_to_february_28_and_march_1():
    counts = normalize_days({"2024-03-01": 3, "2024-02-28": 1, "2024-02-29": 2})
    stats = calculate_streaks(counts, today=date(2024, 3, 1))

    assert stats.current == Streak(date(2024, 2, 28), date(2024, 3, 1))
    assert stats.current.length == 3


def test_future_activity_neither_counts_nor_turns_stale_rows_into_a_current_streak():
    counts = {TODAY + DAY: 9, TODAY - 2 * DAY: 2}
    stats = calculate_streaks(counts, today=TODAY)

    assert stats.current is None
    assert stats.previous == Streak(TODAY - 2 * DAY, TODAY - 2 * DAY)
    assert stats.total_contributions == 2
    assert stats.active_days == 1
    assert stats.window_start == TODAY - 2 * DAY


def test_calendar_supports_minimum_representable_date():
    assert calculate_streaks({date.min: 1}, today=date.min).current == Streak(date.min, date.min)


def test_normalize_shuffled_mapping_rows_and_pairs_and_deduplicates():
    rows = iter(
        [
            {"date": TODAY.isoformat(), "count": 4},
            (TODAY - 2 * DAY, 1),
            (TODAY, 4),
            {"date": TODAY - DAY, "count": 0},
        ]
    )

    assert normalize_days(rows) == {TODAY - 2 * DAY: 1, TODAY - DAY: 0, TODAY: 4}
    assert normalize_days({TODAY.isoformat(): 4, TODAY: 4}) == {TODAY: 4}


def test_conflicting_duplicate_counts_are_rejected():
    with pytest.raises(ValueError, match="Conflicting contribution counts for 2026-12-11"):
        normalize_days([(TODAY, 0), (TODAY.isoformat(), 4)])


@pytest.mark.parametrize("count", [-1, True, False, "1", 1.5, None])
def test_normalize_rejects_invalid_counts(count):
    with pytest.raises(ValueError, match="counts"):
        normalize_days([(TODAY, count)])


@pytest.mark.parametrize(
    "invalid",
    [
        "",
        "2026-02-29",
        "20261211",
        "2026-W50-5",
        "2026-12-1",
        " 2026-12-11",
        1,
        None,
        datetime(2026, 12, 11),
    ],
)
def test_normalize_rejects_invalid_or_noncanonical_dates(invalid):
    with pytest.raises(ValueError, match="dates"):
        normalize_days([(invalid, 1)])


@pytest.mark.parametrize("row", [{"date": TODAY}, (TODAY,), None])
def test_normalize_rejects_malformed_rows(row):
    with pytest.raises(ValueError, match="date and count"):
        normalize_days([row])


def test_current_truncation_uses_observed_or_explicit_window_start():
    counts = {TODAY - DAY: 1, TODAY: 1}
    limited = calculate_streaks(counts, today=TODAY, history_complete=False)
    bounded = calculate_streaks(
        counts, today=TODAY, history_complete=False, window_start=TODAY - 2 * DAY
    )

    assert limited.current_truncated
    assert not limited.previous_truncated
    assert not bounded.current_truncated
    assert bounded.window_start == TODAY - 2 * DAY


@pytest.mark.parametrize("current_count", [0, 1])
def test_previous_truncation_flags_ended_streaks_with_and_without_current(current_count):
    counts = {TODAY - 2 * DAY: 1, TODAY - DAY: 0, TODAY: current_count}
    stats = calculate_streaks(counts, today=TODAY, history_complete=False)

    assert stats.previous_truncated
    assert not stats.current_truncated


def test_incomplete_empty_window_never_truncates_a_streak():
    stats = calculate_streaks({}, today=TODAY, history_complete=False)

    assert stats.window_start is None
    assert not stats.current_truncated
    assert not stats.previous_truncated


def test_analyze_streaks_preserves_keys_and_uses_the_previous_runs_end_date():
    rows = [(TODAY, 1), (TODAY - 2 * DAY, 1), (TODAY - 3 * DAY, 3)]
    assert analyze_streaks(rows, today=TODAY) == {
        "current_streak": 1,
        "previous_streak": 2,
        "last_active_day": (TODAY - 2 * DAY).isoformat(),
        "at_risk": False,
        "longest_streak": 2,
    }
    assert analyze_streaks([(TODAY, 1)], today=TODAY)["last_active_day"] is None


def test_analyze_streaks_defaults_to_calendar_today(monkeypatch):
    class Calendar(date):
        @classmethod
        def today(cls):
            return TODAY

    monkeypatch.setattr("ghstreak.streak.date", Calendar)

    assert analyze_streaks([{"date": "2026-12-08", "count": 5}]) == {
        "current_streak": 0,
        "previous_streak": 1,
        "last_active_day": "2026-12-08",
        "at_risk": False,
        "longest_streak": 1,
    }


@pytest.mark.parametrize("token", [None, "explicit-token"])
def test_get_contributions_delegates_and_returns_newest_first(monkeypatch, token):
    fetch = Mock(
        return_value=ContributionHistory(
            "octocat", {TODAY - DAY: 4, TODAY: 0}, TODAY, TODAY - DAY, TODAY, False
        )
    )
    monkeypatch.setattr("ghstreak.github.fetch_contribution_history", fetch)

    assert get_contributions("octocat", token=token) == [
        {"date": "2026-12-11", "count": 0},
        {"date": "2026-12-10", "count": 4},
    ]
    fetch.assert_called_once_with("octocat", days=365, token=token)


def test_legacy_main_delegates_its_arguments_and_exit_code(monkeypatch):
    cli_main = Mock(return_value=1)
    monkeypatch.setattr("ghstreak.cli.main", cli_main)

    assert main(["octocat"]) == 1
    cli_main.assert_called_once_with(["octocat"])
