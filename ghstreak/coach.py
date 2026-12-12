"""Terminal formatting shared by the inline coach and Streak Studio."""

from __future__ import annotations

import unicodedata

from .streak import ContributionMix, Streak, StreakInsights, WeekdayStats


def format_countdown(seconds: int) -> str:
    if seconds <= 0:
        return "0m"
    hours, minutes = divmod(seconds // 60, 60)
    if hours:
        return f"{hours}h {minutes}m"
    return f"{minutes}m" if minutes else "<1m"


def _cell_width(char: str) -> int:
    if unicodedata.combining(char):
        return 0
    return 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1


def _text_width(value: str) -> int:
    return sum(map(_cell_width, value))


def _clip(value: str, width: int) -> str:
    if width <= 0:
        return ""
    if _text_width(value) <= width:
        return value
    used = 0
    for index, char in enumerate(value):
        used += _cell_width(char)
        if used >= width:
            return value[:index] + "…"
    return value


def _status(insights: StreakInsights, *, show_count: bool = True) -> tuple[str, str]:
    if insights.stats.at_risk:
        countdown = insights.seconds_left_today
        suffix = f" · {format_countdown(countdown)} left" if countdown is not None else ""
        return "▲ AT RISK" + suffix, "33"
    if insights.stats.current:
        suffix = f" · {insights.today_contributions} today" if show_count else ""
        return "● ACTIVE" + suffix, "32"
    return "○ INACTIVE", "90"


def _progress(ratio: float, width: int) -> str:
    filled = round(max(0.0, min(1.0, ratio)) * width)
    return "█" * filled + "░" * (width - filled)


def _momentum(insights: StreakInsights) -> str:
    value = insights.momentum_pct
    label = f"{insights.recent_30d_avg:.1f}/day"
    if value is not None and round(value) != 0:
        label += f" · {'▲' if value > 0 else '▼'} {value:+.0f}%"
    elif value is not None:
        label += " · 0%"
    return label


def _peak(insights: StreakInsights) -> str:
    if insights.peak_day is None:
        return "Peak: —"
    fmt = "%b %d, %Y" if insights.window_days > 365 else "%b %d"
    return f"Peak: {insights.peak_count} on {insights.peak_day:{fmt}}"


def _record_pace(insights: StreakInsights) -> str:
    if insights.at_personal_best:
        return "★ Personal best!"
    if insights.stats.current:
        return f"{insights.days_to_beat_record}d to beat best"
    return "Commit today to start"


def _break_callout(insights: StreakInsights) -> str:
    days = insights.top_break_weekdays
    if not days:
        return "No recorded breaks"
    top = days[:2]
    total = sum(day.break_count for day in days)
    grouped = sum(day.break_count for day in top)
    return f"⚠ {grouped}/{total} breaks on {'/'.join(day.name for day in top)}"


def _weekday_label(day: WeekdayStats) -> str:
    return f"{day.active_rate:>4.0%}" if day.total_days else "   —"


def _mix_parts(mix: ContributionMix, width: int) -> list[tuple[str, str]]:
    """Return a labeled share and its bar segment for each contribution type."""
    parts = []
    cumulative = previous = 0
    for label, count, glyph in zip(
        ("Commits", "PRs", "Rev", "Iss"),
        (mix.commits, mix.pull_requests, mix.reviews, mix.issues),
        "█▓▒░",
    ):
        cumulative += count
        boundary = round(cumulative * width / mix.total)
        parts.append((f"{label} {count / mix.total:.0%}", glyph * (boundary - previous)))
        previous = boundary
    return parts


def _run_days(run: Streak | None, insights: StreakInsights) -> str:
    stats = insights.stats
    truncated = (run == stats.current and stats.current_truncated) or (
        run == stats.previous and stats.previous_truncated
    )
    return f"{run.length}{'+' if truncated else ''}d" if run else "—"


def _run_dates(run: Streak) -> str:
    start, end = run.start, run.end
    if start == end:
        return end.isoformat()
    return f"{start.isoformat()}–{end.isoformat()}"


def _run_tags(run: Streak, insights: StreakInsights, gap: int | None) -> str:
    stats = insights.stats
    tags = []
    if run == stats.current:
        tags.append("at risk" if stats.at_risk else "active")
    if run == stats.longest:
        tags.append("★ best")
    if not tags and gap is not None:
        tags.append(f"{gap}d gap")
    return " · ".join(tags)


def format_coach(
    login: str, insights: StreakInsights, *, color: bool = True, width: int = 76
) -> str:
    """Render a fixed-width card using the observed contribution history."""
    width = min(96, max(64, width))
    usable = width - 4
    left_width = (usable - 3) // 2
    right_width = usable - left_width - 3

    def cell(value: str, size: int, style: str = "") -> str:
        value = _clip(value, size)
        padding = " " * (size - _text_width(value))
        styled = f"\x1b[{style}m{value}\x1b[0m" if color and style and value else value
        return styled + padding

    def row(value: str, style: str = "") -> str:
        return f"│ {cell(value, usable, style)} │"

    def pair(left: str, right: str, left_style: str = "", right_style: str = "") -> str:
        return f"│ {cell(left, left_width, left_style)} │ {cell(right, right_width, right_style)} │"

    stats = insights.stats
    current = _run_days(stats.current, insights)
    if stats.current:
        current = f"{current[:-1]} {'day' if current == '1d' else 'days'}"
        current += f" / {_run_days(stats.longest, insights)} best"
    else:
        current = "0 days"

    status, status_style = _status(insights)
    scope = "all-time" if stats.history_complete else f"last {insights.window_days}d"
    # The login normally comes from GitHub. Keep arbitrary caller-supplied text on one line.
    safe_login = "".join(char for char in login if char.isprintable())
    status_width = min(_text_width(status), usable // 2)
    header_width = usable - status_width - 2
    title = f"{_clip(f'@{safe_login}', header_width - _text_width(scope) - 3)} · {scope}"
    top = "╭" + "─" * (width - 2) + "╮"
    rule = "├" + "─" * (width - 2) + "┤"
    bottom = "╰" + "─" * (width - 2) + "╯"
    lines = [
        top,
        f"│ {cell(title, header_width, '1')}  {cell(status, status_width, status_style)} │",
        rule,
        pair("Streak & Record Pace", "Momentum & Activity", "1", "1"),
        pair(current, f"30d: {_momentum(insights)}"),
        pair(
            f"{_progress(insights.record_progress, min(20, left_width - 5))} "
            f"{insights.record_progress:.0%}",
            f"Active: {stats.active_days}/{insights.window_days}d · {insights.active_rate:.0%}",
            "32",
        ),
        pair(_record_pace(insights), f"Median streak: {insights.median_streak:g}d"),
        pair("", _peak(insights)),
        rule,
        pair("Weekday Reliability", "Contribution Mix", "1", "1"),
    ]

    mix = insights.mix
    right: list[tuple[str, str]] = []
    if mix is not None and mix.total:
        parts = _mix_parts(mix, right_width)
        right.append(("".join(segment for _, segment in parts), "36"))
        right.extend((" · ".join(label for label, _ in parts[i : i + 2]), "") for i in (0, 2))
    else:
        right.append(("No mix data", ""))
    right.extend(
        [
            (f"Previous: {_run_days(stats.previous, insights)}", ""),
            (f"Longest: {_run_days(stats.longest, insights)}", ""),
            (f"Total runs: {len(insights.runs)}", ""),
            (
                f"Avg gap: {insights.avg_gap:.1f}d"
                if insights.avg_gap is not None
                else "Avg gap: —",
                "",
            ),
        ]
    )
    right.extend([("", "")] * (len(insights.weekdays) - len(right)))
    weakest = insights.weakest_weekday
    for day, (detail, style) in zip(insights.weekdays, right):
        marker = "◀" if day == weakest else ""
        bar = _progress(day.active_rate, min(18, left_width - 12))
        lines.append(
            pair(
                f"{day.name} {bar} {_weekday_label(day)} {marker}",
                detail,
                "33" if day == weakest else "32",
                style,
            )
        )
    heading = "─ Recent & Record Streaks "
    lines.extend(
        [
            pair(_break_callout(insights), ""),
            "├" + heading + "─" * (width - 2 - len(heading)) + "┤",
        ]
    )

    featured = list(
        dict.fromkeys(
            run
            for run in (stats.current, stats.previous, stats.longest, *insights.runs[:4])
            if run is not None
        )
    )[:4]
    if featured:
        gap_by_run = dict(zip(insights.runs, insights.gaps_before))
        for run in sorted(featured, key=lambda run: run.end, reverse=True):
            bar = _progress(run.length / stats.longest.length, min(20, usable - 49))
            tags = _run_tags(run, insights, gap_by_run[run])
            lines.append(
                row(f"{bar}  {_run_days(run, insights):>6}  {_run_dates(run):<21}  {tags}")
            )
    else:
        lines.append(row("No streaks yet"))
    lines.append(bottom)
    return "\n".join(lines)
