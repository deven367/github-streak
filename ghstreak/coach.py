"""Inline Streak Coach terminal dashboard rendered with Rich."""

from __future__ import annotations

import io
import unicodedata
from datetime import date

from rich import box
from rich.console import Console, Group
from rich.panel import Panel
from rich.rule import Rule
from rich.table import Table
from rich.text import Text

from .streak import ContributionMix, Streak, StreakInsights, WeekdayStats

GREEN = "#3fb950"
AMBER = "#e3b341"
RED = "#f85149"
BLUE = "#58a6ff"
PURPLE = "#bc8cff"
MUTED = "#8b949e"
BORDER = "#30363d"
HEADING = "bold #f0f6fc"


def format_countdown(seconds: int) -> str:
    """Format remaining seconds until local midnight."""
    if seconds <= 0:
        return "0m"
    if seconds < 60:
        return "<1m"
    hours, remainder = divmod(seconds, 3600)
    minutes = remainder // 60
    return f"{hours}h {minutes}m" if hours else f"{minutes}m"


def _char_width(char: str) -> int:
    if unicodedata.combining(char):
        return 0
    return 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1


def _text_width(text: str) -> int:
    return sum(_char_width(char) for char in text)


def _clip(text: str, width: int) -> str:
    if width <= 0 or _text_width(text) <= width:
        return "" if width <= 0 else text
    if width == 1:
        return "…"
    out: list[str] = []
    used = 0
    for char in text:
        size = _char_width(char)
        if used + size > width - 1:
            break
        out.append(char)
        used += size
    return "".join(out) + "…"


def _status(insights: StreakInsights, *, show_count: bool = True) -> tuple[str, str]:
    if insights.stats.at_risk:
        countdown = insights.seconds_left_today
        suffix = f" · {format_countdown(countdown)} left" if countdown is not None else ""
        return "▲ AT RISK" + suffix, AMBER
    if insights.stats.current:
        suffix = f" · {insights.today_contributions} today" if show_count else ""
        return "● ACTIVE" + suffix, GREEN
    return "○ INACTIVE", MUTED


def _progress(ratio: float, width: int) -> str:
    filled = round(max(0.0, min(1.0, ratio)) * width)
    return "━" * filled + "─" * (width - filled)


def _bar(ratio: float, width: int) -> str:
    if width <= 0:
        return ""
    clamped = max(0.0, min(1.0, ratio))
    filled = max(1, round(clamped * width)) if clamped > 0 else 0
    return "━" * filled + " " * (width - filled)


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
    for label, count in (
        ("Commits", mix.commits),
        ("PRs", mix.pull_requests),
        ("Rev", mix.reviews),
        ("Iss", mix.issues),
    ):
        cumulative += count
        boundary = round(cumulative * width / mix.total)
        parts.append((f"{label} {count / mix.total:.0%}", "━" * (boundary - previous)))
        previous = boundary
    return parts


def _run_days(run: Streak | None, insights: StreakInsights) -> str:
    stats = insights.stats
    truncated = (run == stats.current and stats.current_truncated) or (
        run == stats.previous and stats.previous_truncated
    )
    return f"{run.length}{'+' if truncated else ''}d" if run else "—"


def _run_dates(run: Streak, reference_year: int | None = None) -> str:
    start, end = run.start, run.end
    if start == end:
        if reference_year is None or end.year == reference_year:
            return f"{end:%b %d}"
        return f"{end:%b %d, %Y}"
    if start.year == end.year:
        if reference_year is None or end.year == reference_year:
            return f"{start:%b %d} → {end:%b %d}"
        return f"{start:%b %d} → {end:%b %d, %Y}"
    return f"{start:%b %d '%y} → {end:%b %d '%y}"


def _run_tags(run: Streak, insights: StreakInsights, gap: int | None) -> str:
    stats = insights.stats
    tags = []
    if run == stats.current:
        tags.append("at risk" if stats.at_risk else "active")
    if run == stats.longest:
        tags.append("★ best")
    if not tags and gap is not None:
        tags.append(f"after {gap}d off")
    return " · ".join(tags)


def _meter(ratio: float, width: int, color: str) -> Text:
    line = Text(_progress(ratio, width), style=BORDER)
    line.stylize(color, 0, line.plain.count("━"))
    return line


def _hero(insights: StreakInsights, width: int) -> list[Text]:
    stats = insights.stats
    color = _status(insights)[1]
    days = _run_days(stats.current, insights)[:-1] if stats.current else "0"
    hero = Text(f"{days} {'day' if days == '1' else 'days'}", f"bold {color}")
    if stats.longest:
        hero.append(f" / {_run_days(stats.longest, insights)} best", MUTED)
    meter = _meter(insights.record_progress, width - 5, color)
    meter.append(f"{insights.record_progress:>5.0%}", color)
    pace = Text(_record_pace(insights), BLUE if insights.at_personal_best else MUTED)
    return [hero, meter, pace]


def _weekday_lines(insights: StreakInsights, width: int) -> list[Text]:
    lines = []
    for day in insights.weekdays:
        weak = day == insights.weakest_weekday
        color = RED if weak else GREEN if day.active_rate >= 0.5 else AMBER
        line = Text(day.name + " ", RED if weak else MUTED)
        line.append(_meter(day.active_rate, width - 11, color))
        line.append(" " + _weekday_label(day), color if day.total_days else MUTED)
        if weak:
            line.append(" ◀", RED)
        lines.append(line)
    lines.append(Text(_break_callout(insights), AMBER if insights.top_break_weekdays else MUTED))
    return lines


def _mix_lines(insights: StreakInsights, width: int) -> list[Text]:
    if not insights.mix or not insights.mix.total:
        return [Text("No mix data", MUTED)]
    parts = _mix_parts(insights.mix, width)
    bar = Text()
    labels = []
    for (label, segment), color in zip(parts, (GREEN, BLUE, PURPLE, AMBER)):
        bar.append(segment, color)
        labels.append(Text(label, color))
    joiner = Text(" · ", MUTED)
    return [bar, joiner.join(labels[:2]), joiner.join(labels[2:])]


def _run_cells(
    run: Streak, insights: StreakInsights, gap: int | None, width: int
) -> tuple[Text, Text, Text, Text]:
    stats = insights.stats
    color = BLUE if run == stats.longest else GREEN
    if run == stats.current:
        color = AMBER if stats.at_risk else GREEN
    special = run in (stats.current, stats.longest)
    ratio = run.length / stats.longest.length if stats.longest else 1
    dates = _run_dates(run, (stats.window_end or date.today()).year)
    note = Text(_run_tags(run, insights, gap), color if special else MUTED)
    if run == stats.longest:
        note.highlight_words(["★ best"], BLUE)
    return (
        Text(_run_days(run, insights), f"bold {color}" if special else "bold", justify="right"),
        Text(_bar(ratio, width), color),
        Text(dates),
        note,
    )


def _featured_runs(insights: StreakInsights, width: int) -> Table | Text:
    stats = insights.stats
    if not insights.runs:
        return Text("No streaks yet", MUTED)
    featured = list(
        dict.fromkeys(
            run
            for run in (stats.current, stats.previous, stats.longest, *insights.runs[:4])
            if run is not None
        )
    )[:4]
    gaps = dict(zip(insights.runs, insights.gaps_before))
    runs = Table.grid()
    runs.add_column(width=6, justify="right")
    # Allow 23 columns for a cross-year date range and six for cell padding.
    bar_width = min(22, width - 52)
    runs.add_column(width=bar_width + 4)
    runs.add_column(width=width - bar_width - 27)
    runs.add_column(width=17)
    runs.add_row(*(Text(label, MUTED) for label in ("DAYS", "", "DATES", "NOTE")))
    for run in sorted(featured, key=lambda run: run.end, reverse=True):
        days, bar, dates, note = _run_cells(run, insights, gaps[run], bar_width)
        bar.pad_left(2)
        runs.add_row(days, bar, dates, note)
    return runs


def format_coach(
    login: str, insights: StreakInsights, *, color: bool = True, width: int = 76
) -> str:
    """Render the inline dashboard, preserving terminal cell widths in plain text."""
    width = min(96, max(64, width))
    buf = io.StringIO()
    # Rich needs both dimensions to honor an explicit width under TERM=dumb.
    console = Console(
        file=buf,
        width=width,
        height=25,
        force_terminal=color,
        no_color=not color,
        color_system="truecolor" if color else None,
        highlight=False,
        soft_wrap=False,
    )
    usable = width - 4
    left = (usable - 3) // 2
    right = usable - left - 3
    stats = insights.stats
    status, accent = _status(insights)
    scope = "all-time" if stats.history_complete else f"last {insights.window_days}d"
    safe_login = "".join(char for char in login if char.isprintable())
    name = _clip("@" + safe_login, usable - len(scope) - _text_width(status) - 5)
    header = Table.grid(expand=True)
    header.add_column(ratio=1)
    header.add_column(justify="right")
    header.add_row(
        Text.assemble((name, HEADING), (f" · {scope}", MUTED)),
        Text(status, f"bold {accent}"),
    )

    def pair(title: str, rows: list[Text], other: str, details: list[Text]) -> Table:
        grid = Table.grid()
        grid.add_column(width=left)
        grid.add_column(width=3)
        grid.add_column(width=right)
        grid.add_row(
            Group(Text(title, HEADING), *rows),
            Text("\n".join([" │ "] * (1 + max(len(rows), len(details)))), BORDER),
            Group(Text(other, HEADING), *details),
        )
        return grid

    momentum = _momentum(insights)
    recent = Text("30d: " + momentum)
    if "▲" in momentum or "▼" in momentum:
        recent.stylize(GREEN if "▲" in momentum else RED, recent.plain.index("·") + 2)
    activity = [
        recent,
        Text(f"Active: {stats.active_days}/{insights.window_days}d · {insights.active_rate:.0%}"),
        Text(f"Median streak: {insights.median_streak:g}d"),
        Text(_peak(insights)),
    ]
    mix = _mix_lines(insights, right)
    mix.append(Text())
    gap = f"{insights.avg_gap:.1f}d" if insights.avg_gap is not None else "—"
    for label, value in (
        ("Previous:", _run_days(stats.previous, insights)),
        ("Longest:", _run_days(stats.longest, insights)),
        ("Runs:", str(len(insights.runs))),
        ("Avg gap:", gap),
    ):
        mix.append(Text.assemble((f"{label:<10}", MUTED), value))
    body = Group(
        header,
        Rule(style=BORDER),
        pair("STREAK & RECORD PACE", _hero(insights, left), "MOMENTUM & ACTIVITY", activity),
        Rule(style=BORDER),
        pair("WHERE STREAKS BREAK", _weekday_lines(insights, left), "CONTRIBUTION MIX", mix),
        Rule(Text("RECENT & RECORD STREAKS", HEADING), style=BORDER, align="left"),
        _featured_runs(insights, usable),
    )
    console.print(Panel(body, box=box.ROUNDED, border_style=BORDER))
    return buf.getvalue().rstrip()
