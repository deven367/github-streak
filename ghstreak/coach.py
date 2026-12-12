"""Inline Streak Coach terminal dashboard using pure standard-library ANSI."""

from __future__ import annotations

import unicodedata
from datetime import date

from .streak import ContributionMix, Streak, StreakInsights, WeekdayStats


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
        return "▲ AT RISK" + suffix, "33"
    if insights.stats.current:
        suffix = f" · {insights.today_contributions} today" if show_count else ""
        return "● ACTIVE" + suffix, "32"
    return "○ INACTIVE", "90"


def _progress(ratio: float, width: int) -> str:
    filled = round(max(0.0, min(1.0, ratio)) * width)
    return "━" * filled + "─" * (width - filled)


def _progress_styled(ratio: float, width: int, fill_style: str, *, color: bool) -> str:
    filled = round(max(0.0, min(1.0, ratio)) * width)
    fill_part = "━" * filled
    rest_part = "─" * (width - filled)
    if not color:
        return fill_part + rest_part
    out = ""
    if fill_part:
        out += f"\x1b[{fill_style}m{fill_part}\x1b[0m"
    if rest_part:
        out += f"\x1b[90m{rest_part}\x1b[0m"
    return out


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


def _paint(text: str, style: str, *, color: bool) -> str:
    return f"\x1b[{style}m{text}\x1b[0m" if color and style and text else text


def _mix_bar_styled(parts: list[tuple[str, str]], *, color: bool) -> str:
    styles = ("32", "36", "35", "33")
    return "".join(
        _paint(segment, style, color=color) for (_, segment), style in zip(parts, styles) if segment
    )


def format_coach(
    login: str, insights: StreakInsights, *, color: bool = True, width: int = 76
) -> str:
    """Render a fixed-width card using the observed contribution history."""
    width = min(96, max(64, width))
    usable = width - 4
    left_width = (usable - 3) // 2
    right_width = usable - left_width - 3
    border_c = "90"

    def b(text: str) -> str:
        return _paint(text, border_c, color=color)

    def cell(value: str, size: int, style: str = "") -> str:
        value = _clip(value, size)
        padding = " " * (size - _text_width(value))
        return _paint(value, style, color=color) + padding

    def raw_cell(rendered: str, visible_len: int, size: int) -> str:
        return rendered + " " * max(0, size - visible_len)

    def row(value: str, style: str = "") -> str:
        return f"{b('│')} {cell(value, usable, style)} {b('│')}"

    def pair(left: str, right: str, left_style: str = "", right_style: str = "") -> str:
        return (
            f"{b('│')} {cell(left, left_width, left_style)} "
            f"{b('│')} {cell(right, right_width, right_style)} {b('│')}"
        )

    stats = insights.stats
    ref_year: int | None = stats.window_end.year if stats.window_end is not None else date.today().year
    cur_style = "33" if stats.at_risk else "32"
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

    top = b("╭" + "─" * (width - 2) + "╮")
    split_top = b("├" + "─" * (left_width + 2) + "┬" + "─" * (right_width + 2) + "┤")
    split_mid = b("├" + "─" * (left_width + 2) + "┼" + "─" * (right_width + 2) + "┤")
    bottom = b("╰" + "─" * (width - 2) + "╯")

    prog_width = min(20, left_width - 5)
    pct_label = f" {insights.record_progress:.0%}"
    prog_rendered = _progress_styled(insights.record_progress, prog_width, cur_style, color=color)
    prog_visible = prog_width + len(pct_label)
    active_right = f"Active: {stats.active_days}/{insights.window_days}d · {insights.active_rate:.0%}"

    lines = [
        top,
        f"{b('│')} {cell(title, header_width, '1')}  {cell(status, status_width, status_style)} {b('│')}",
        split_top,
        pair("STREAK & RECORD PACE", "MOMENTUM & ACTIVITY", "1", "1"),
        pair(current, f"30d: {_momentum(insights)}", cur_style if stats.current else "90", ""),
        (
            f"{b('│')} {raw_cell(prog_rendered + pct_label, prog_visible, left_width)} "
            f"{b('│')} {cell(active_right, right_width)} {b('│')}"
        ),
        pair(_record_pace(insights), f"Median streak: {insights.median_streak:g}d", "90", ""),
        pair("", _peak(insights)),
        split_mid,
        pair("WEEKDAY RELIABILITY", "CONTRIBUTION MIX", "1", "1"),
    ]

    mix = insights.mix
    right_rows: list[tuple[str, int, str | None]] = []
    if mix is not None and mix.total:
        parts = _mix_parts(mix, right_width)
        bar_len = sum(len(seg) for _, seg in parts)
        right_rows.append((_mix_bar_styled(parts, color=color), bar_len, None))
        for i in (0, 2):
            leg = " · ".join(label for label, _ in parts[i : i + 2])
            right_rows.append((leg, _text_width(leg), ""))
    else:
        right_rows.append(("No mix data", len("No mix data"), "90"))
    for text in (
        f"Previous: {_run_days(stats.previous, insights)}",
        f"Longest:  {_run_days(stats.longest, insights)}",
        f"Runs:     {len(insights.runs)}",
        f"Avg gap:  {insights.avg_gap:.1f}d" if insights.avg_gap is not None else "Avg gap:  —",
    ):
        right_rows.append((text, _text_width(text), ""))
    while len(right_rows) < len(insights.weekdays):
        right_rows.append(("", 0, ""))

    weakest = insights.weakest_weekday
    wd_bar_width = min(18, left_width - 12)
    for day, (detail, detail_len, detail_style) in zip(insights.weekdays, right_rows):
        is_weak = day == weakest
        day_style = "31" if is_weak else ("33" if day.active_rate < 0.5 and day.total_days else "32")
        marker = " ◀" if is_weak else ""
        wd_bar = _progress_styled(day.active_rate, wd_bar_width, day_style, color=color)
        pct = _weekday_label(day)
        left_plain_len = 4 + wd_bar_width + 1 + len(pct) + len(marker)
        left_rendered = (
            f"{_paint(day.name, '31' if is_weak else '90', color=color)} "
            f"{wd_bar} {_paint(pct + marker, '31' if is_weak else '', color=color)}"
        )
        right_cell = (
            raw_cell(detail, detail_len, right_width)
            if detail_style is None
            else cell(detail, right_width, detail_style)
        )
        lines.append(
            f"{b('│')} {raw_cell(left_rendered, left_plain_len, left_width)} "
            f"{b('│')} {right_cell} {b('│')}"
        )

    heading = "─ RECENT & RECORD STREAKS "
    # Build bottom junction of the 2-column section transitioning to full-width streaks list
    if len(heading) <= left_width + 2:
        runs_rule = b(
            "├"
            + heading
            + "─" * (left_width + 2 - len(heading))
            + "┴"
            + "─" * (right_width + 2)
            + "┤"
        )
    else:
        runs_rule = b("├" + heading + "─" * (width - 2 - len(heading)) + "┤")

    lines.extend(
        [
            pair(_break_callout(insights), "", "33" if insights.top_break_weekdays else "90", ""),
            runs_rule,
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
        ordered = sorted(featured, key=lambda run: run.end, reverse=True)
        dates_list = [_run_dates(run, ref_year) for run in ordered]
        date_col = max(15, max(len(d) for d in dates_list))
        bar_width = max(6, min(16, usable - 6 - date_col - 16))
        for run, dates in zip(ordered, dates_list):
            ratio = run.length / stats.longest.length if stats.longest else 0.0
            bar_str = _bar(ratio, bar_width)
            days_txt = f"{_run_days(run, insights):>5}"
            tags = _run_tags(run, insights, gap_by_run[run])
            if run == stats.current:
                bar_style = cur_style
                tag_style = cur_style
            elif run == stats.longest:
                bar_style = "36"
                tag_style = "36"
            else:
                bar_style = "32"
                tag_style = "90"
            tag_max = max(0, usable - (len(days_txt) + 2 + bar_width + 2 + date_col + 2))
            clipped_tags = _clip(tags, tag_max)
            line_visible = len(days_txt) + 2 + bar_width + 2 + date_col + 2 + _text_width(clipped_tags)
            rendered = (
                f"{_paint(days_txt, bar_style if run in (stats.current, stats.longest) else '1', color=color)}  "
                f"{_paint(bar_str, bar_style, color=color)}  "
                f"{dates:<{date_col}}  "
                f"{_paint(clipped_tags, tag_style, color=color)}"
            )
            lines.append(f"{b('│')} {raw_cell(rendered, line_visible, usable)} {b('│')}")
    else:
        lines.append(row("No streaks yet", "90"))
    lines.append(bottom)
    return "\n".join(lines)
