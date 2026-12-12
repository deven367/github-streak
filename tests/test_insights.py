from dataclasses import FrozenInstanceError
from datetime import date, datetime, timedelta, timezone

import pytest

from ghstreak import ContributionMix, Streak, calculate_insights, calculate_streaks

DAY = timedelta(days=1)
TODAY = date(2026, 12, 11)


@pytest.mark.parametrize("field", ["commits", "pull_requests", "reviews", "issues"])
@pytest.mark.parametrize("value", [-1, False, True, 1.5, "2", None])
def test_mix_requires_nonnegative_integer_fields(field, value):
    with pytest.raises(ValueError, match=field):
        ContributionMix(**{field: value})


def test_mix_can_be_added_and_is_frozen():
    first = ContributionMix(4, 1, 2, 0)
    second = ContributionMix(1, 0, 3, 1)
    assert first + second == ContributionMix(5, 1, 5, 1)
    assert (first + second).total == 12
    assert first + ContributionMix() == first
    with pytest.raises(FrozenInstanceError):
        first.commits = 7


def test_streak_insights_integrate_sparse_runs_and_ignore_future_data():
    counts = {
        TODAY - offset * DAY: count
        for offset, count in {
            20: 0,
            16: 7,
            15: 3,
            14: 2,
            13: 1,
            8: 1,
            1: 7,
            0: 2,
            -1: 40,
        }.items()
    }
    mix = ContributionMix(15, 4, 3, 1)
    result = calculate_insights(counts, today=TODAY, mix=mix)
    assert result.stats == calculate_streaks(counts, today=TODAY)
    assert result.runs == (
        Streak(TODAY - DAY, TODAY),
        Streak(TODAY - 8 * DAY, TODAY - 8 * DAY),
        Streak(TODAY - 16 * DAY, TODAY - 13 * DAY),
    )
    assert result.gaps_before == (6, 4, None)
    assert result.today_contributions == 2
    assert result.seconds_left_today is None
    assert result.days_to_beat_record == 3
    assert not result.at_personal_best
    assert result.record_progress == 0.5
    assert result.window_days == 21
    assert result.active_rate == 7 / 21
    assert result.recent_30d_avg == result.window_daily_avg == 23 / 21
    assert result.momentum_pct == 0.0
    assert result.median_streak == 2.0
    assert result.avg_gap == 5.0
    assert (result.peak_day, result.peak_count) == (TODAY - DAY, 7)
    assert result.mix == mix


def test_window_averages_include_missing_dates_and_respect_explicit_bounds():
    result = calculate_insights(
        {TODAY: 9, TODAY - 29 * DAY: 3, TODAY - 30 * DAY: 4, TODAY - 45 * DAY: 100},
        today=TODAY,
        window_start=TODAY - 39 * DAY,
    )
    assert result.window_days == 40
    assert result.stats.total_contributions == 16
    assert result.recent_30d_avg == result.window_daily_avg == 0.4
    assert result.stats.active_days == 3
    assert result.peak_day == TODAY


@pytest.mark.parametrize("recent, older, expected", [(15, 5, 25.0), (0, 20, -100.0)])
def test_momentum_compares_recent_activity_to_full_window(recent, older, expected):
    result = calculate_insights(
        {TODAY: recent, TODAY - 40 * DAY: older},
        today=TODAY,
        window_start=TODAY - 49 * DAY,
    )
    assert result.momentum_pct == pytest.approx(expected)


@pytest.mark.parametrize("start, days", [(None, 0), (TODAY, 1)])
def test_empty_window_has_stable_defaults(start, days):
    result = calculate_insights({}, today=TODAY, window_start=start)
    assert result.runs == result.gaps_before == result.top_break_weekdays == ()
    assert result.window_days == days
    assert result.recent_30d_avg == result.window_daily_avg == result.active_rate == 0.0
    assert result.median_streak == result.record_progress == 0.0
    assert result.avg_gap is result.peak_day is result.momentum_pct is result.mix is None
    assert result.peak_count == result.days_to_beat_record == 0
    assert not result.at_personal_best
    assert sum(day.total_days for day in result.weekdays) == days
    assert result.weakest_weekday is None


def test_equal_weekdays_do_not_flag_a_weakest_day():
    all_active = calculate_insights(
        {TODAY - offset * DAY: 1 for offset in range(14)},
        today=TODAY,
        window_start=TODAY - 13 * DAY,
    )
    assert all_active.weakest_weekday is None
    all_empty = calculate_insights({}, today=TODAY, window_start=TODAY - 13 * DAY)
    assert all_empty.weakest_weekday is None


def test_rolling_weekday_rates_and_break_counts_exclude_today():
    # Friday today. Both earlier runs ended Saturday, so Sunday counts both breaks.
    start = TODAY - 19 * DAY
    counts = {TODAY - offset * DAY: 1 for offset in (13, 7, 6, 1)}
    result = calculate_insights(counts, today=TODAY, window_start=start)
    assert result.stats.at_risk
    assert [day.name for day in result.weekdays] == [
        "Mon",
        "Tue",
        "Wed",
        "Thu",
        "Fri",
        "Sat",
        "Sun",
    ]
    assert [day.total_days for day in result.weekdays] == [3, 3, 3, 3, 3, 2, 3]
    assert [day.active_days for day in result.weekdays] == [0, 0, 0, 1, 1, 2, 0]
    assert [day.break_count for day in result.weekdays] == [0, 0, 0, 0, 0, 0, 2]
    assert result.weakest_weekday == result.weekdays[6]
    assert result.top_break_weekdays == (result.weekdays[6],)
    tomorrow = calculate_insights(counts, today=TODAY + DAY, window_start=start)
    assert not tomorrow.stats.at_risk
    assert tomorrow.weekdays[4].break_count == 1
    assert [day.weekday for day in tomorrow.top_break_weekdays] == [6, 4]


def test_weekday_ties_favor_latest_weak_day_and_earliest_ranked_break():
    result = calculate_insights(
        {date(2026, 12, 7): 1, date(2026, 12, 9): 1},
        today=TODAY,
        window_start=date(2026, 12, 7),
    )
    assert result.weakest_weekday.name == "Thu"
    assert [day.name for day in result.top_break_weekdays] == ["Tue", "Thu"]


def test_record_ties_are_the_personal_best_and_inactive_needs_record_plus_one():
    counts = {TODAY - offset * DAY: 1 for offset in (0, 1, 8, 9)}
    result = calculate_insights(counts, today=TODAY)
    assert result.at_personal_best
    assert result.record_progress == 1.0
    assert result.days_to_beat_record == 0
    assert result.stats.longest == result.stats.current
    inactive = calculate_insights(counts, today=TODAY + 2 * DAY)
    assert inactive.stats.current is None
    assert inactive.days_to_beat_record == 3


@pytest.mark.parametrize("tz", [None, timezone(timedelta(hours=-5))])
def test_countdown_handles_naive_and_aware_datetimes(tz):
    now = datetime(2026, 12, 11, 19, 45, 34, tzinfo=tz)
    result = calculate_insights({}, today=TODAY, now=now)
    assert result.seconds_left_today == 4 * 3600 + 14 * 60 + 26


def test_date_boundaries_without_overflow():
    first = calculate_insights({date.min: 2}, today=date.min)
    assert first.today_contributions == 2
    assert first.window_days == 1
    assert first.weekdays[0].active_days == 1
    last = calculate_insights({date.max: 3}, today=date.max, now=datetime.max)
    assert last.seconds_left_today == 0
    assert last.at_personal_best
