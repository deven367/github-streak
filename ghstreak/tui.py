"""Interactive Streak Studio and its terminal-independent controller."""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime
from textwrap import wrap
from typing import Literal

from .coach import (
    _break_callout,
    _clip,
    _mix_parts,
    _momentum,
    _peak,
    _progress,
    _record_pace,
    _run_dates,
    _run_days,
    _run_tags,
    _status,
    _weekday_label,
    format_countdown,
)
from .github import ContributionHistory, GitHubError
from .streak import Streak, StreakInsights, _seconds_to_midnight, calculate_insights

Tab = Literal["insights", "calendar"]
Fetcher = Callable[..., ContributionHistory]


class TuiState:
    """Manage selection, calendar navigation, and history independently of curses."""

    def __init__(
        self,
        history: ContributionHistory,
        insights: StreakInsights | None = None,
        *,
        all_time: bool = False,
    ) -> None:
        self.history = history
        self.insights = insights if insights is not None else self._analyze(history)
        self.active_tab: Tab = "insights"
        self.sort_mode: Literal["recent", "longest"] = "recent"
        self.selected_run_index = 0
        self.highlighted_run = self.insights.stats.current or self.insights.stats.longest
        self.cursor_date = history.today
        self.all_time = all_time
        self.status_message = ""
        self.prompt_mode = False
        self.prompt_buffer = ""

    @staticmethod
    def _analyze(history: ContributionHistory, now: datetime | None = None) -> StreakInsights:
        return calculate_insights(
            history.counts,
            today=history.today,
            history_complete=history.history_complete,
            window_start=history.window_start,
            mix=history.mix,
            now=now,
        )

    @property
    def effective_window_start(self) -> date:
        return min(self.insights.stats.window_start or self.history.today, self.history.today)

    def displayed_runs(self) -> list[Streak]:
        if self.sort_mode == "longest":
            return sorted(self.insights.runs, key=lambda run: (run.length, run.end), reverse=True)
        return list(self.insights.runs)

    def selected_run(self) -> Streak | None:
        runs = self.displayed_runs()
        return runs[self.selected_run_index] if runs else None

    def run_for_date(self, day: date) -> tuple[Streak, int] | None:
        for run in self.insights.runs:
            if run.start <= day <= run.end:
                return run, (day - run.start).days + 1
        return None

    def switch_tab(self, tab: str | None = None) -> None:
        if tab is None:
            tab = "calendar" if self.active_tab == "insights" else "insights"
        if tab in ("1", "insights"):
            self.active_tab = "insights"
        elif tab in ("2", "calendar"):
            self.active_tab = "calendar"

    def toggle_sort(self) -> None:
        selected = self.selected_run()
        self.sort_mode = "longest" if self.sort_mode == "recent" else "recent"
        self.selected_run_index = self.displayed_runs().index(selected) if selected else 0

    def move_run_selection(self, delta: int) -> None:
        runs = self.displayed_runs()
        if runs:
            self.selected_run_index = max(0, min(len(runs) - 1, self.selected_run_index + delta))
            self.highlighted_run = runs[self.selected_run_index]

    def jump_to_selected_run_calendar(self) -> None:
        run = self.selected_run()
        if run:
            self.highlighted_run = run
            self.cursor_date = run.end
            self.switch_tab("calendar")

    def jump_to_cursor_run_insights(self) -> None:
        match = self.run_for_date(self.cursor_date)
        if match:
            self.highlighted_run = match[0]
            self.selected_run_index = self.displayed_runs().index(match[0])
            self.switch_tab("insights")

    def move_cursor_days(self, delta_days: int) -> None:
        ordinal = self.cursor_date.toordinal() + delta_days
        floor = self.effective_window_start.toordinal()
        ceiling = self.history.today.toordinal()
        self.cursor_date = date.fromordinal(max(floor, min(ceiling, ordinal)))

    def jump_adjacent_run(self, direction: int) -> None:
        if direction < 0:
            candidates = (run for run in self.insights.runs if run.end < self.cursor_date)
        elif direction > 0:
            candidates = (
                run for run in reversed(self.insights.runs) if run.start > self.cursor_date
            )
        else:
            return
        run = next(candidates, None)
        if run:
            self.highlighted_run = run
            self.cursor_date = run.end

    def update_history(self, history: ContributionHistory, *, now: datetime | None = None) -> None:
        same_user = self.history.login.casefold() == history.login.casefold()
        selected = self.selected_run() if same_user else None
        highlighted = self.highlighted_run if same_user else None
        follow_today = self.cursor_date == self.history.today or not same_user
        insights = self._analyze(history, now)
        self.history, self.insights = history, insights
        if follow_today:
            self.cursor_date = history.today
        self.move_cursor_days(0)

        def find_run(old: Streak | None) -> Streak | None:
            if old is None:
                return None
            return next(
                (run for run in insights.runs if old.start <= run.end and run.start <= old.end),
                None,
            )

        selection = find_run(selected)
        self.selected_run_index = self.displayed_runs().index(selection) if selection else 0
        self.highlighted_run = (
            find_run(highlighted) or selection or insights.stats.current or insights.stats.longest
        )

    def describe_cursor_day(self) -> str:
        day = self.cursor_date
        count = self.history.counts.get(day, 0)
        description = f"{day:%a, %b} {day.day}, {day.year} · {count} "
        description += "contribution" if count == 1 else "contributions"
        match = self.run_for_date(day)
        if match:
            run, index = match
            stats = self.insights.stats
            label = ""
            if run == stats.current:
                label = "current "
            elif run == stats.longest:
                label = "longest "
            elif run == stats.previous:
                label = "previous "
            return f"{description} · day {index} of {_run_days(run, self.insights)} {label}streak"
        if day == self.history.today and self.insights.stats.at_risk:
            seconds = self.insights.seconds_left_today
            suffix = f" ({format_countdown(seconds)} left)" if seconds is not None else ""
            return f"{description} · at risk{suffix}"
        if day < self.history.today:
            for run in self.insights.runs:
                if (day - run.end).days == 1:
                    return f"{description} · broke {_run_days(run, self.insights)} streak"
        return description

    def _reload(
        self,
        fetcher: Fetcher,
        username: str,
        *,
        all_time: bool,
        days: int | None,
        now: datetime | None,
        on_loading: Callable[[str], None] | None = None,
    ) -> None:
        if on_loading is not None:
            scope = "all-time" if all_time else f"@{username}"
            on_loading(f"Loading {scope}…")
        try:
            history = fetcher(username, days=None if all_time else days, all_time=all_time)
            self.update_history(history, now=now)
        except (GitHubError, ValueError) as exc:
            self.status_message = f"Error: {exc}"
            return
        self.all_time = all_time
        self.status_message = f"Loaded @{history.login}"

    def handle_key(
        self,
        key: str,
        *,
        fetcher: Fetcher,
        days: int | None = None,
        now: datetime | None = None,
        on_loading: Callable[[str], None] | None = None,
    ) -> bool:
        """Apply a normalized keystroke. Return False when the user exits."""
        if self.prompt_mode:
            if key in ("escape", "enter"):
                username = self.prompt_buffer.strip().lstrip("@")
                self.prompt_mode = False
                self.prompt_buffer = ""
                if key == "enter" and username:
                    self._reload(
                        fetcher,
                        username,
                        all_time=self.all_time,
                        days=days,
                        now=now,
                        on_loading=on_loading,
                    )
            elif key == "backspace":
                self.prompt_buffer = self.prompt_buffer[:-1]
            elif len(key) == 1 and key.isprintable():
                self.prompt_buffer += key
            return True

        if key == "q":
            return False
        if key in ("1", "2", "tab"):
            self.switch_tab(None if key == "tab" else key)
        elif key == "u":
            self.prompt_mode = True
            self.status_message = ""
        elif key in ("r", "a"):
            mode = not self.all_time if key == "a" else self.all_time
            self._reload(
                fetcher,
                self.history.login,
                all_time=mode,
                days=days,
                now=now,
                on_loading=on_loading,
            )
        elif self.active_tab == "insights":
            if key == "s":
                self.toggle_sort()
            elif key == "enter":
                self.jump_to_selected_run_calendar()
            elif key in ("up", "k", "down", "j"):
                self.move_run_selection(-1 if key in ("up", "k") else 1)
        elif key == "enter":
            self.jump_to_cursor_run_insights()
        elif key in ("left", "right", "up", "down"):
            self.move_cursor_days({"left": -7, "right": 7, "up": -1, "down": 1}[key])
        elif key in ("[", "p", "]", "n"):
            self.jump_adjacent_run(-1 if key in ("[", "p") else 1)
        return True


def _calendar_viewport(state: TuiState, available_weeks: int) -> tuple[int, int]:
    """Return the first visible Sunday as an ordinal and the number of weeks."""
    start = state.effective_window_start.toordinal()
    end = state.history.today.toordinal()
    first_sunday = start - start % 7
    num_weeks = (end - first_sunday) // 7 + 1
    visible_weeks = min(num_weeks, available_weeks)
    cursor_week = (state.cursor_date.toordinal() - first_sunday) // 7
    offset = max(0, min(num_weeks - visible_weeks, cursor_week - visible_weeks // 2))
    return first_sunday + 7 * offset, visible_weeks


def _write(
    screen, curses, y: int, x: int, value: str, attr: int = 0, *, width: int | None = None
) -> None:
    rows, cols = screen.getmaxyx()
    remaining = cols - x - 1
    if width is not None:
        remaining = min(remaining, width)
    if value and 0 <= y < rows and x >= 0 and remaining > 0:
        try:
            screen.addstr(y, x, _clip(value, remaining), attr)
        except curses.error:
            pass


def _palette(curses) -> tuple[int, ...]:
    if not curses.has_colors() or os.environ.get("NO_COLOR"):
        return (0,) * 8
    background = curses.COLOR_BLACK
    try:
        curses.use_default_colors()
        background = -1
    except curses.error:
        pass
    gradient = (
        (236, 22, 28, 34, 46)
        if curses.COLORS >= 256
        else (
            curses.COLOR_WHITE,
            curses.COLOR_GREEN,
            curses.COLOR_GREEN,
            curses.COLOR_YELLOW,
            curses.COLOR_CYAN,
        )
    )
    pairs = []
    for index, foreground in enumerate(
        (*gradient, curses.COLOR_YELLOW, curses.COLOR_RED, curses.COLOR_CYAN), start=1
    ):
        attr = 0
        if index < curses.COLOR_PAIRS:
            try:
                curses.init_pair(index, foreground, background)
                attr = curses.color_pair(index)
            except curses.error:
                pass
        pairs.append(attr)
    return tuple(pairs)


def _draw_insights(screen, curses, state: TuiState, palette: tuple[int, ...]) -> None:
    rows, cols = screen.getmaxyx()
    wide = cols >= 88
    analysis = state.insights
    stats = analysis.stats
    current = _run_days(stats.current, analysis) if stats.current else "0d"
    width = min(43, cols // 2 - 2) if wide else cols - 3
    header = curses.A_BOLD | palette[7]

    def left(y: int, value: str, attr: int = 0) -> None:
        _write(screen, curses, y, 1, value, attr, width=width)

    left(2, "Streak & Record Pace", header)
    left(
        3,
        f"{current} / {_run_days(stats.longest, analysis)} best · {_record_pace(analysis)}",
    )
    left(
        4,
        f"{_progress(analysis.record_progress, 18)} {analysis.record_progress:.0%}"
        f" · {analysis.active_rate:.0%} active",
        palette[2],
    )
    left(5, "Weekday Reliability", header)

    if wide and rows >= 19:
        for i, day in enumerate(analysis.weekdays, start=6):
            attr = palette[5] | curses.A_BOLD if day == analysis.weakest_weekday else palette[2]
            left(i, f"{day.name} {_progress(day.active_rate, 14)} {_weekday_label(day)}", attr)
        next_row = 13
    else:
        per_row = 3 if wide else 4
        for i in range(0, 7, per_row):
            x = 1
            for day in analysis.weekdays[i : i + per_row]:
                attr = palette[5] | curses.A_BOLD if day == analysis.weakest_weekday else 0
                _write(
                    screen,
                    curses,
                    6 + i // per_row,
                    x,
                    f"{day.name} {_progress(day.active_rate, 3)} {_weekday_label(day)}",
                    attr,
                )
                x += 14
        next_row = 7 + 6 // per_row
    left(next_row, _break_callout(analysis), palette[5])

    mix = analysis.mix
    if mix and mix.total:
        parts = _mix_parts(mix, 16 if wide else 13)
        bar = "".join(segment for _, segment in parts)
        legend = " · ".join(label for label, _ in parts)
        if wide:
            left(next_row + 1, "Contribution Mix", header)
            left(next_row + 2, bar, palette[7])
            left(next_row + 3, legend)
        else:
            left(next_row + 1, f"Contribution Mix  {bar}", header)
            left(next_row + 2, legend)
    else:
        left(next_row + 1, "Contribution Mix · No mix data", header)

    run_y = 2 if wide else next_row + 3
    run_x = width + 3 if wide else 1
    _write(screen, curses, run_y, run_x, f"All Streak Runs  sort: [{state.sort_mode}]", header)
    footer_y = rows - (4 if wide else 3)
    capacity = max(0, footer_y - run_y - 1)
    runs = state.displayed_runs()
    if runs and capacity:
        start = max(0, min(len(runs) - capacity, state.selected_run_index - capacity + 1))
        gaps = dict(zip(analysis.runs, analysis.gaps_before))
        for index, run in enumerate(runs[start : start + capacity], start=start):
            selected = index == state.selected_run_index
            attr = curses.A_REVERSE if selected else 0
            bar = _progress(run.length / stats.longest.length, min(8, max(4, cols - run_x - 42)))
            tags = _run_tags(run, analysis, None)
            gap = f"{gaps[run]}d gap" if gaps[run] is not None else ""
            if wide and run.start.year == run.end.year and run.start != run.end:
                dates = f"{run.start.isoformat()}–{run.end:%m-%d}"
            else:
                dates = _run_dates(run)
            text = f"{'›' if selected else ' '} {bar} {_run_days(run, analysis):>4}  "
            text += " · ".join(part for part in (dates, tags, gap) if part)
            _write(screen, curses, run_y + 1 + index - start, run_x, text, attr)
    elif capacity:
        _write(screen, curses, run_y + 1, run_x, "No streaks yet")
    momentum = f"30d {_momentum(analysis)}"
    summary = f"{_peak(analysis)}  ·  Median {analysis.median_streak:g}d"
    if wide:
        _write(screen, curses, footer_y, run_x, momentum, palette[7])
        _write(screen, curses, footer_y + 1, run_x, summary, palette[7])
    else:
        _write(screen, curses, footer_y, 1, f"{momentum}  ·  {summary}", palette[7])


def _draw_calendar(screen, curses, state: TuiState, palette: tuple[int, ...]) -> None:
    _, cols = screen.getmaxyx()
    header = curses.A_BOLD | palette[7]
    sunday, weeks = _calendar_viewport(state, (cols - 8) // 2)
    first = state.effective_window_start.toordinal()
    last = state.history.today.toordinal()
    highlight = state.highlighted_run
    previous_month = None
    label_end = 0
    for week in range(weeks):
        week_start = sunday + week * 7
        if week_start <= last:
            first_in_week = date.fromordinal(max(week_start, first))
            last_in_week = date.fromordinal(min(week_start + 6, last))
            month = first_in_week if week == 0 else last_in_week
            month_x = 6 + week * 2
            if month.month != previous_month and month_x >= label_end:
                _write(screen, curses, 2, month_x, f"{month:%b}", header)
                previous_month = month.month
                label_end = month_x + 4
        for offset in range(7):
            ordinal = week_start + offset
            if not first <= ordinal <= last:
                continue
            day = date.fromordinal(ordinal)
            count = state.history.counts.get(day, 0)
            level = sum(count >= threshold for threshold in (1, 3, 6, 10))
            attr = palette[level] | (curses.A_DIM if level == 1 else 0)
            glyph = "▪" if count else "·"
            if highlight and highlight.start <= day <= highlight.end:
                glyph = "◆"
                attr |= curses.A_BOLD
            if day == state.cursor_date:
                attr |= curses.A_REVERSE
            _write(screen, curses, 3 + offset, 6 + week * 2, glyph, attr)
    for y, name in enumerate(("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"), start=3):
        _write(screen, curses, y, 1, name)
    _write(screen, curses, 10, 1, "· 0  ▪ activity  ◆ streak", palette[7])
    if first < sunday or last >= sunday + 7 * weeks:
        visible_start = date.fromordinal(max(first, sunday))
        visible_end = date.fromordinal(min(last, sunday + 7 * weeks - 1))
        dates = f"{visible_start.isoformat()} to {visible_end.isoformat()}"
        _write(screen, curses, 10, cols - len(dates) - 2, dates)
    border = "─" * (cols - 4)
    title = "╭─ Selected Day "
    _write(screen, curses, 11, 1, title + border[len(title) - 1 :] + "╮", header)
    summary = wrap(state.describe_cursor_day(), width=cols - 7, max_lines=2)
    for index in range(2):
        line = summary[index] if index < len(summary) else ""
        _write(screen, curses, 12 + index, 1, f"│ {line:<{cols - 7}}  │")
    _write(screen, curses, 14, 1, f"╰{border}╯")
    analysis = state.insights
    stats = analysis.stats
    _write(
        screen,
        curses,
        15,
        1,
        "  ·  ".join(
            f"{label} {_run_days(run, analysis)}"
            for label, run in (
                ("Current", stats.current),
                ("Previous", stats.previous),
                ("Longest", stats.longest),
            )
        ),
    )


def _draw(screen, curses, state: TuiState, palette: tuple[int, ...], days: int | None) -> None:
    screen.erase()
    rows, cols = screen.getmaxyx()
    if rows < 18 or cols < 60:
        _write(screen, curses, 0, 0, "Terminal too small (min 60×18)")
    else:
        for label, tab, x in (("[1] Insights", "insights", 1), ("[2] Calendar", "calendar", 15)):
            attr = curses.A_REVERSE if tab == state.active_tab else curses.A_BOLD
            _write(screen, curses, 0, x, label, attr)
        if state.all_time:
            scope = "ALL"
        elif days is not None:
            scope = f"{days}d"
        elif state.insights.window_days > 365:
            scope = f"{state.insights.window_days}d"
        else:
            scope = "1Y"
        status, _ = _status(state.insights, show_count=False)
        status_style = (
            palette[5]
            if state.insights.stats.at_risk
            else (palette[2] if state.insights.stats.current else 0)
        )
        _write(screen, curses, 0, 29, f"[{scope}] {status}", status_style | curses.A_BOLD)
        _write(screen, curses, 1, 1, f"@{state.history.login}", curses.A_BOLD)
        if state.active_tab == "insights":
            _draw_insights(screen, curses, state, palette)
        else:
            _draw_calendar(screen, curses, state, palette)

    if state.prompt_mode:
        prompt = "Switch user: "
        tail = state.prompt_buffer[-max(1, cols - len(prompt) - 3) :]
        _write(screen, curses, rows - 1, 1, prompt + tail + "▏", curses.A_BOLD)
    else:
        calendar = state.active_tab == "calendar"
        keys = "↑↓←→ Move [/] Runs" if calendar else "↑↓ Select s Sort"
        keys += "  ↵ Jump u User a Scope r Refresh q Quit"
        _write(screen, curses, rows - 1, 1, keys, curses.A_DIM)
        _write(screen, curses, rows - 2, 1, state.status_message, palette[6])
    screen.refresh()


def run_tui(
    history: ContributionHistory,
    *,
    fetcher: Fetcher,
    all_time: bool = False,
    days: int | None = None,
) -> int:
    """Start Streak Studio and restore the terminal when it exits."""
    try:
        import curses
    except ImportError:
        raise ValueError("Streak Studio requires Python with curses support.") from None

    def start(screen) -> int:
        if hasattr(curses, "set_escdelay"):
            try:
                curses.set_escdelay(25)
            except curses.error:
                pass
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        screen.timeout(15_000)
        palette = _palette(curses)
        clock = datetime.now()
        state = TuiState(
            history,
            TuiState._analyze(history, clock if history.today == clock.date() else None),
            all_time=all_time,
        )
        keys = {
            curses.KEY_UP: "up",
            curses.KEY_DOWN: "down",
            curses.KEY_LEFT: "left",
            curses.KEY_RIGHT: "right",
            curses.KEY_ENTER: "enter",
            curses.KEY_BACKSPACE: "backspace",
            curses.KEY_RESIZE: "resize",
            "\n": "enter",
            "\r": "enter",
            "\t": "tab",
            "\x1b": "escape",
            "\x7f": "backspace",
            "\b": "backspace",
        }
        def show_loading(message: str) -> None:
            state.status_message = message
            _draw(screen, curses, state, palette, days)

        while True:
            _draw(screen, curses, state, palette, days)
            try:
                raw = screen.get_wch()
            except curses.error:
                raw = None
            now = datetime.now()
            if raw is not None and not state.handle_key(
                keys.get(raw, raw if isinstance(raw, str) else ""),
                fetcher=fetcher,
                days=days,
                now=now,
                on_loading=show_loading,
            ):
                return 0
            if now.replace(second=0, microsecond=0) != clock.replace(second=0, microsecond=0):
                if state.insights.stats.at_risk:
                    seconds = (
                        _seconds_to_midnight(now) if now.date() == state.history.today else None
                    )
                    state.insights = replace(state.insights, seconds_left_today=seconds)
                clock = now

    try:
        return curses.wrapper(start)
    except KeyboardInterrupt:
        return 0
    except curses.error as exc:
        raise ValueError(f"Could not start the terminal interface ({exc}).") from None
