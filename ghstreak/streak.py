"""Calendar streak analysis and compatibility adapters."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from statistics import mean, median

_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


@dataclass(frozen=True)
class Streak:
    start: date
    end: date

    def __post_init__(self) -> None:
        if self.start > self.end:
            raise ValueError("A streak's start must be on or before its end.")

    @property
    def length(self) -> int:
        return (self.end - self.start).days + 1


@dataclass(frozen=True)
class StreakStats:
    current: Streak | None
    previous: Streak | None
    longest: Streak | None
    at_risk: bool
    total_contributions: int
    active_days: int
    window_start: date | None
    window_end: date | None
    history_complete: bool
    current_truncated: bool = False
    previous_truncated: bool = False


@dataclass(frozen=True)
class ContributionMix:
    commits: int = 0
    pull_requests: int = 0
    reviews: int = 0
    issues: int = 0

    def __post_init__(self) -> None:
        for name in ("commits", "pull_requests", "reviews", "issues"):
            count = getattr(self, name)
            if isinstance(count, bool) or not isinstance(count, int) or count < 0:
                raise ValueError(f"{name} must be a non-negative integer.")

    @property
    def total(self) -> int:
        return self.commits + self.pull_requests + self.reviews + self.issues

    def __add__(self, other: ContributionMix) -> ContributionMix:
        if not isinstance(other, ContributionMix):
            return NotImplemented
        return ContributionMix(
            self.commits + other.commits,
            self.pull_requests + other.pull_requests,
            self.reviews + other.reviews,
            self.issues + other.issues,
        )


@dataclass(frozen=True)
class WeekdayStats:
    weekday: int
    name: str
    active_days: int
    total_days: int
    active_rate: float
    break_count: int


@dataclass(frozen=True)
class StreakInsights:
    stats: StreakStats
    runs: tuple[Streak, ...]
    gaps_before: tuple[int | None, ...]
    today_contributions: int
    seconds_left_today: int | None
    days_to_beat_record: int
    at_personal_best: bool
    record_progress: float
    recent_30d_avg: float
    window_daily_avg: float
    momentum_pct: float | None
    window_days: int
    active_rate: float
    median_streak: float
    avg_gap: float | None
    peak_day: date | None
    peak_count: int
    weekdays: tuple[WeekdayStats, ...]
    weakest_weekday: WeekdayStats | None
    top_break_weekdays: tuple[WeekdayStats, ...]
    mix: ContributionMix | None


def normalize_days(
    days_data: Mapping[date | str, int]
    | Iterable[Mapping[str, date | str | int] | tuple[date | str, int]],
) -> dict[date, int]:
    """Convert calendar rows into unique, validated date/count entries."""
    counts: dict[date, int] = {}
    rows = days_data.items() if isinstance(days_data, Mapping) else days_data
    for row in rows:
        try:
            raw_day, count = (row["date"], row["count"]) if isinstance(row, Mapping) else row
        except (KeyError, TypeError, ValueError):
            raise ValueError("Each row must contain a date and count.") from None

        if isinstance(raw_day, str):
            try:
                day = date.fromisoformat(raw_day)
            except ValueError:
                raise ValueError("Contribution dates must use YYYY-MM-DD.") from None
            if day.isoformat() != raw_day:
                raise ValueError("Contribution dates must use YYYY-MM-DD.")
        elif isinstance(raw_day, date) and not isinstance(raw_day, datetime):
            day = raw_day
        else:
            raise ValueError("Contribution dates must be dates or YYYY-MM-DD strings.")  # noqa: TRY004

        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise ValueError("Contribution counts must be non-negative integers.")
        if counts.setdefault(day, count) != count:
            raise ValueError(f"Conflicting contribution counts for {day.isoformat()}.")
    return counts


def calculate_streaks(
    counts: Mapping[date, int],
    *,
    today: date,
    history_complete: bool = True,
    window_start: date | None = None,
) -> StreakStats:
    """Summarize consecutive active days through the given reference date."""
    observed = {day: count for day, count in counts.items() if day <= today}
    active = sorted(day for day, count in observed.items() if count > 0)
    return _summarize(observed, active, _active_runs(active), today, history_complete, window_start)


def _active_runs(active: list[date]) -> tuple[Streak, ...]:
    runs: list[Streak] = []
    if active:
        start = end = active[0]
        for day in active[1:]:
            if (day - end).days != 1:
                runs.append(Streak(start, end))
                start = day
            end = day
        runs.append(Streak(start, end))
    return tuple(reversed(runs))


def _summarize(
    observed: Mapping[date, int],
    active: list[date],
    runs: tuple[Streak, ...],
    today: date,
    history_complete: bool,
    window_start: date | None,
) -> StreakStats:
    current = previous = None
    at_risk = False
    if runs:
        newest = runs[0]
        days_since_active = (today - newest.end).days
        if days_since_active <= 1:
            current = newest
            previous = runs[1] if len(runs) > 1 else None
            at_risk = days_since_active == 1
        else:
            previous = newest

    effective_start = window_start if window_start is not None else min(observed, default=None)
    limited = not history_complete and effective_start is not None
    return StreakStats(
        current=current,
        previous=previous,
        longest=max(runs, key=lambda run: (run.length, run.end), default=None),
        at_risk=at_risk,
        total_contributions=sum(observed.values()),
        active_days=len(active),
        window_start=effective_start,
        window_end=today,
        history_complete=history_complete,
        current_truncated=limited and current is not None and current.start <= effective_start,
        previous_truncated=limited and previous is not None and previous.start <= effective_start,
    )


def _seconds_to_midnight(now: datetime) -> int:
    midnight = datetime.combine(now.date(), time.min, tzinfo=now.tzinfo)
    if now.date() == date.max:
        return int((timedelta(days=1) - (now - midnight)).total_seconds())
    tomorrow = midnight + timedelta(days=1)
    if now.utcoffset() is not None:
        # Timestamp subtraction follows the actual elapsed time across DST changes.
        return int(tomorrow.timestamp() - now.timestamp())
    return int((tomorrow - now).total_seconds())


def _weekday_stats(
    active: list[date], runs: tuple[Streak, ...], today: date, start: date | None, days: int
) -> tuple[WeekdayStats, ...]:
    active_days = [0] * 7
    breaks = [0] * 7
    for day in active:
        active_days[day.weekday()] += 1
    for run in runs:
        if (today - run.end).days > 1:
            breaks[(run.end.weekday() + 1) % 7] += 1

    full_weeks, extra_days = divmod(days, 7)
    first_weekday = start.weekday() if start is not None else 0
    weekdays = []
    for weekday, name in enumerate(_WEEKDAYS):
        total = full_weeks + ((weekday - first_weekday) % 7 < extra_days)
        count = active_days[weekday]
        weekdays.append(
            WeekdayStats(
                weekday, name, count, total, count / total if total else 0.0, breaks[weekday]
            )
        )
    return tuple(weekdays)


def calculate_insights(
    counts: Mapping[date, int],
    *,
    today: date,
    history_complete: bool = True,
    window_start: date | None = None,
    mix: ContributionMix | None = None,
    now: datetime | None = None,
) -> StreakInsights:
    """Measure streaks and contribution patterns over the inclusive observation window."""
    observed = {
        day: count
        for day, count in counts.items()
        if day <= today and (window_start is None or day >= window_start)
    }
    active = sorted(day for day, count in observed.items() if count > 0)
    runs = _active_runs(active)
    stats = _summarize(observed, active, runs, today, history_complete, window_start)
    start = stats.window_start
    window_days = max(0, (today - start).days + 1) if start is not None else 0
    recent_days = min(window_days, 30)
    recent_total = sum(count for day, count in observed.items() if (today - day).days < recent_days)
    recent_avg = recent_total / recent_days if recent_days else 0.0
    daily_avg = stats.total_contributions / window_days if window_days else 0.0
    gaps = [(newer.start - older.end).days - 1 for newer, older in zip(runs, runs[1:])]
    peak = max(active, key=lambda day: (observed[day], day), default=None)
    weekdays = _weekday_stats(active, runs, today, start, window_days)
    current, longest = stats.current, stats.longest
    at_best = current is not None and current == longest
    current_length = current.length if current is not None else 0
    longest_length = longest.length if longest is not None else 0
    days_to_beat = 0
    if longest is not None and not at_best and current_length <= longest_length:
        days_to_beat = longest_length - current_length + 1

    observed_weekdays = [day for day in weekdays if day.total_days]
    if (
        len({day.active_rate for day in observed_weekdays}) <= 1
        and len({day.break_count for day in observed_weekdays}) <= 1
    ):
        weakest = None
    else:
        weakest = min(
            observed_weekdays,
            key=lambda day: (day.active_rate, -day.break_count, -day.weekday),
        )

    return StreakInsights(
        stats=stats,
        runs=runs,
        gaps_before=(*gaps, None) if runs else (),
        today_contributions=observed.get(today, 0),
        seconds_left_today=_seconds_to_midnight(now) if now is not None else None,
        days_to_beat_record=days_to_beat,
        at_personal_best=at_best,
        record_progress=current_length / longest_length if longest_length else 0.0,
        recent_30d_avg=recent_avg,
        window_daily_avg=daily_avg,
        momentum_pct=(recent_avg - daily_avg) / daily_avg * 100.0 if daily_avg > 0 else None,
        window_days=window_days,
        active_rate=stats.active_days / window_days if window_days else 0.0,
        median_streak=float(median(run.length for run in runs)) if runs else 0.0,
        avg_gap=float(mean(gaps)) if gaps else None,
        peak_day=peak,
        peak_count=observed[peak] if peak is not None else 0,
        weekdays=weekdays,
        weakest_weekday=weakest,
        top_break_weekdays=tuple(
            sorted(
                (day for day in weekdays if day.break_count),
                key=lambda day: (-day.break_count, day.active_rate, day.weekday),
            )
        ),
        mix=mix,
    )


def analyze_streaks(days_data, *, today: date | None = None) -> dict:
    """Return streak statistics in the original dictionary format."""
    stats = calculate_streaks(
        normalize_days(days_data), today=today if today is not None else date.today()
    )
    return {
        "current_streak": stats.current.length if stats.current else 0,
        "previous_streak": stats.previous.length if stats.previous else 0,
        "last_active_day": stats.previous.end.isoformat() if stats.previous else None,
        "at_risk": stats.at_risk,
        "longest_streak": stats.longest.length if stats.longest else 0,
    }


def get_contributions(username: str, days: int = 365, *, token: str | None = None) -> list[dict]:
    """Fetch contribution rows in reverse chronological order."""
    from .github import fetch_contribution_history

    history = fetch_contribution_history(username, days=days, token=token)
    return [
        {"date": day.isoformat(), "count": history.counts[day]}
        for day in sorted(history.counts, reverse=True)
    ]


def main(argv=None) -> int:
    from .cli import main as cli_main

    return cli_main(argv)
