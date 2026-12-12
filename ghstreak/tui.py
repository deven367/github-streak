"""Interactive Streak Studio and its terminal-independent controller."""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime
from textwrap import wrap
from typing import Literal

from .coach import (
    _bar,
    _break_callout,
    _clip,
    _mix_parts,
    _momentum,
    _peak,
    _record_pace,
    _run_dates,
    _run_days,
    _run_tags,
    _status,
    _text_width,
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
        start = self.insights.stats.window_start or self.history.window_start
        return min(start, self.history.today)

    def displayed_runs(self) -> list[Streak]:
        runs = list(self.insights.runs)
        if self.sort_mode == "longest":
            runs.sort(key=lambda run: (run.length, run.end), reverse=True)
        return runs

    def selected_run(self) -> Streak | None:
        runs = self.displayed_runs()
        if not runs:
            return None
        self.selected_run_index = max(0, min(len(runs) - 1, self.selected_run_index))
        return runs[self.selected_run_index]

    def run_for_date(self, day: date) -> tuple[Streak, int] | None:
        for run in self.insights.runs:
            if run.start <= day <= run.end:
                return run, (day - run.start).days + 1
        return None

    def _select_run(self, run: Streak | None) -> None:
        runs = self.displayed_runs()
        if run in runs:
            self.selected_run_index = runs.index(run)
            self.highlighted_run = run
        elif runs:
            self.selected_run_index = max(0, min(len(runs) - 1, self.selected_run_index))
            self.highlighted_run = runs[self.selected_run_index]
        else:
            self.selected_run_index = 0
            self.highlighted_run = None

    def switch_tab(self, tab: str | None = None) -> None:
        if tab is None:
            self.active_tab = "calendar" if self.active_tab == "insights" else "insights"
        elif tab in ("1", "insights"):
            self.active_tab = "insights"
        elif tab in ("2", "calendar"):
            self.active_tab = "calendar"

    def toggle_sort(self) -> None:
        current = self.selected_run()
        self.sort_mode = "longest" if self.sort_mode == "recent" else "recent"
        self._select_run(current)

    def move_run_selection(self, delta: int) -> None:
        runs = self.displayed_runs()
        if not runs:
            return
        self.selected_run_index = max(0, min(len(runs) - 1, self.selected_run_index + delta))
        self.highlighted_run = runs[self.selected_run_index]

    def jump_to_selected_run_calendar(self) -> None:
        run = self.selected_run()
        if run is None:
            return
        self.highlighted_run = run
        self.cursor_date = max(self.effective_window_start, min(self.history.today, run.end))
        self.active_tab = "calendar"

    def jump_to_cursor_run_insights(self) -> None:
        match = self.run_for_date(self.cursor_date)
        if match is None:
            return
        self._select_run(match[0])
        self.active_tab = "insights"

    def move_cursor_days(self, delta_days: int) -> None:
        start = self.effective_window_start.toordinal()
        end = self.history.today.toordinal()
        target = max(start, min(end, self.cursor_date.toordinal() + delta_days))
        self.cursor_date = date.fromordinal(target)

    def jump_adjacent_run(self, direction: int) -> None:
        chronological = list(reversed(self.insights.runs))
        if not chronological:
            return
        if direction < 0:
            candidates = [run for run in chronological if run.end < self.cursor_date]
            target = candidates[-1] if candidates else chronological[0]
        else:
            candidates = [run for run in chronological if run.end > self.cursor_date]
            target = candidates[0] if candidates else chronological[-1]
        self._select_run(target)
        self.cursor_date = max(self.effective_window_start, min(self.history.today, target.end))

    def update_history(
        self, history: ContributionHistory, *, now: datetime | None = None
    ) -> None:
        same_login = history.login.casefold() == self.history.login.casefold()
        previous = self.selected_run() if same_login else None
        self.history = history
        clock = now if now is not None and now.date() == history.today else None
        self.insights = self._analyze(history, clock)
        runs = self.displayed_runs()
        if not same_login:
            self.selected_run_index = 0
            self.highlighted_run = (
                self.insights.stats.current or self.insights.stats.longest or (runs[0] if runs else None)
            )
            self.cursor_date = history.today
            return

        replacement = None
        if previous is not None:
            replacement = next(
                (run for run in runs if run == previous or run.start == previous.start), None
            )
        self._select_run(
            replacement or self.insights.stats.current or (runs[0] if runs else None)
        )
        self.cursor_date = max(
            self.effective_window_start, min(history.today, self.cursor_date)
        )

    def describe_cursor_day(self) -> str:
        day = self.cursor_date
        count = self.history.counts.get(day, 0)
        label_day = f"{day:%a, %b} {day.day}, {day.year}"
        contribs = f"{count} {'contribution' if count == 1 else 'contributions'}"
        description = f"{label_day} · {contribs}"
        match = self.run_for_date(day)
        if match is not None:
            run, index = match
            label = "current " if run == self.insights.stats.current else ""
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
        elif key in ("left", "h", "right", "l", "up", "k", "down", "j"):
            deltas = {
                "left": -7,
                "h": -7,
                "right": 7,
                "l": 7,
                "up": -1,
                "k": -1,
                "down": 1,
                "j": 1,
            }
            self.move_cursor_days(deltas[key])
        elif key in ("[", "p", "]", "n"):
            self.jump_adjacent_run(-1 if key in ("[", "p") else 1)
        return True


def _calendar_viewport(state: TuiState, available_weeks: int) -> tuple[int, int]:
    """Return the first visible Sunday as an ordinal and the number of weeks."""
    available_weeks = max(1, available_weeks)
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
    """Return 9 color attributes:
    0: muted/border, 1-4: heatmap green gradient (2 is primary green),
    5: amber/yellow, 6: red, 7: cyan/blue, 8: purple/magenta.
    """
    if not curses.has_colors() or os.environ.get("NO_COLOR"):
        return (0,) * 9
    background = curses.COLOR_BLACK
    try:
        curses.use_default_colors()
        background = -1
    except curses.error:
        pass
    if curses.COLORS >= 256:
        colors = (240, 22, 34, 40, 46, 214, 203, 75, 141)
    else:
        colors = (
            curses.COLOR_WHITE,
            curses.COLOR_GREEN,
            curses.COLOR_GREEN,
            curses.COLOR_GREEN,
            curses.COLOR_CYAN,
            curses.COLOR_YELLOW,
            curses.COLOR_RED,
            curses.COLOR_CYAN,
            curses.COLOR_MAGENTA,
        )
    pairs = []
    for index, foreground in enumerate(colors, start=1):
        attr = 0
        if index < curses.COLOR_PAIRS:
            try:
                curses.init_pair(index, foreground, background)
                attr = curses.color_pair(index)
            except curses.error:
                pass
        pairs.append(attr)
    return tuple(pairs)


def _box(
    screen,
    curses,
    y: int,
    x: int,
    height: int,
    width: int,
    title: str,
    *,
    right_title: str = "",
    border_attr: int = 0,
    title_attr: int = 0,
    right_attr: int = 0,
) -> None:
    """Draw a rounded Unicode frame with optional left and right header labels."""
    if height < 3 or width < 6:
        return
    inner = width - 2
    _write(screen, curses, y, x, "╭" + "─" * inner + "╮", border_attr)
    if title:
        label = f" {title} "
        _write(screen, curses, y, x + 2, label, title_attr, width=max(0, inner - 2))
    if right_title:
        rlabel = f" {right_title} "
        rx = x + width - 2 - _text_width(rlabel)
        min_rx = x + 3 + _text_width(title) + 2
        if rx >= min_rx:
            _write(screen, curses, y, rx, rlabel, right_attr or border_attr)
    for row in range(y + 1, y + height - 1):
        _write(screen, curses, row, x, "│", border_attr)
        _write(screen, curses, row, x + width - 1, "│", border_attr)
    _write(screen, curses, y + height - 1, x, "╰" + "─" * inner + "╯", border_attr)


def _draw_progress_bar(
    screen,
    curses,
    y: int,
    x: int,
    ratio: float,
    width: int,
    fill_attr: int,
    track_attr: int,
) -> None:
    if width <= 0:
        return
    filled = round(max(0.0, min(1.0, ratio)) * width)
    if filled:
        _write(screen, curses, y, x, "━" * filled, fill_attr)
    if filled < width:
        _write(screen, curses, y, x + filled, "─" * (width - filled), track_attr)


def _draw_insights(screen, curses, state: TuiState, palette: tuple[int, ...]) -> None:
    rows, cols = screen.getmaxyx()
    analysis = state.insights
    stats = analysis.stats
    ref_year = stats.window_end.year if stats.window_end is not None else state.history.today.year
    border_attr = palette[0] | curses.A_DIM
    dim_attr = palette[0] | curses.A_DIM
    title_attr = curses.A_BOLD | palette[7]
    cur_attr = (palette[5] if stats.at_risk else palette[2]) | curses.A_BOLD
    cur_bar_attr = palette[5] if stats.at_risk else palette[2]
    wide = cols >= 88
    body_top = 2
    body_height = rows - 4  # leaves row rows-2 for status, row rows-1 for keybinds
    if body_height < 10:
        return

    if wide:
        left_w = min(44, max(38, cols * 44 // 100))
        right_x = left_w + 2
        right_w = cols - right_x - 1
        left_h = body_height
        right_h = body_height
        right_y = body_top
    else:
        left_w = cols - 2
        right_x = 1
        right_w = cols - 2
        left_h = min(10, body_height // 2)
        right_y = body_top + left_h
        right_h = body_height - left_h

    # --- LEFT PANE: Streak Pace + Weekday Reliability + Work Mix ---
    cur_range = _run_dates(stats.current, ref_year) if stats.current else ""
    _box(
        screen,
        curses,
        body_top,
        1,
        left_h,
        left_w,
        "STREAK & INSIGHTS",
        right_title=cur_range,
        border_attr=border_attr,
        title_attr=title_attr,
        right_attr=dim_attr,
    )
    lx = 3
    lw = left_w - 4
    y = body_top + 1

    # Hero current streak
    if stats.current:
        cur_num = _run_days(stats.current, analysis)
        hero = f"{cur_num[:-1]} {'day' if cur_num == '1d' else 'days'}"
        best_suffix = f" / {_run_days(stats.longest, analysis)} best"
        _write(screen, curses, y, lx, hero, cur_attr, width=lw)
        _write(screen, curses, y, lx + len(hero), best_suffix, dim_attr, width=lw - len(hero))
    else:
        _write(screen, curses, y, lx, "0 days", dim_attr | curses.A_BOLD, width=lw)
        if stats.longest:
            best_suffix = f" / {_run_days(stats.longest, analysis)} best"
            _write(screen, curses, y, lx + 6, best_suffix, dim_attr, width=lw - 6)
    y += 1

    # Record progress bar + pace
    bar_w = min(22, max(10, lw - 6))
    _draw_progress_bar(screen, curses, y, lx, analysis.record_progress, bar_w, cur_bar_attr, dim_attr)
    _write(screen, curses, y, lx + bar_w + 1, f"{analysis.record_progress:>3.0%}", dim_attr)
    y += 1
    pace_line = f"{_record_pace(analysis)} · {analysis.active_rate:.0%} active"
    _write(screen, curses, y, lx, pace_line, dim_attr, width=lw)
    y += 1

    # Weekday Reliability
    if y + 9 < body_top + left_h:
        _write(screen, curses, y, lx, "─" * lw, border_attr)
        y += 1
        _write(screen, curses, y, lx, "WHERE STREAKS BREAK", title_attr, width=lw)
        if analysis.weakest_weekday:
            w = analysis.weakest_weekday
            w_tag = f"{w.name} {w.active_rate:.0%}"
            _write(screen, curses, y, lx + lw - len(w_tag), w_tag, palette[6] | curses.A_BOLD)
        y += 1
        wd_bar_w = max(8, lw - 11)
        for day in analysis.weekdays:
            if y >= body_top + left_h - 1:
                break
            is_weak = day == analysis.weakest_weekday
            name_attr = (palette[6] | curses.A_BOLD) if is_weak else dim_attr
            bar_attr = (
                palette[6]
                if is_weak
                else (palette[5] if day.active_rate < 0.5 and day.total_days else palette[2])
            )
            _write(screen, curses, y, lx, day.name, name_attr)
            _draw_progress_bar(screen, curses, y, lx + 4, day.active_rate, wd_bar_w, bar_attr, dim_attr)
            _write(
                screen,
                curses,
                y,
                lx + 4 + wd_bar_w + 1,
                _weekday_label(day),
                name_attr if is_weak else dim_attr,
            )
            y += 1
        if y < body_top + left_h - 1:
            callout_attr = palette[6] if analysis.top_break_weekdays else dim_attr
            _write(screen, curses, y, lx, _break_callout(analysis), callout_attr, width=lw)
            y += 1
    elif y + 2 < body_top + left_h:
        # Compact weekday summary for short/narrow terminals
        _write(screen, curses, y, lx, "WHERE STREAKS BREAK", title_attr, width=lw)
        y += 1
        x_cur = lx
        for day in analysis.weekdays:
            is_weak = day == analysis.weakest_weekday
            chunk = f"{day.name[:2]}:{day.active_rate:.0%} " if day.total_days else f"{day.name[:2]}:— "
            if x_cur + len(chunk) > lx + lw:
                break
            _write(
                screen,
                curses,
                y,
                x_cur,
                chunk,
                (palette[6] | curses.A_BOLD) if is_weak else dim_attr,
            )
            x_cur += len(chunk)
        y += 1
        if y < body_top + left_h - 1:
            _write(
                screen,
                curses,
                y,
                lx,
                _break_callout(analysis),
                palette[6] if analysis.top_break_weekdays else dim_attr,
                width=lw,
            )
            y += 1

    # Work Mix (when space allows in left pane)
    mix = analysis.mix
    if y + 3 < body_top + left_h:
        _write(screen, curses, y, lx, "─" * lw, border_attr)
        y += 1
        _write(screen, curses, y, lx, "WORK MIX", title_attr, width=lw)
        if mix and mix.total:
            total_lbl = f"{mix.total} total"
            _write(screen, curses, y, lx + lw - len(total_lbl), total_lbl, dim_attr)
            y += 1
            parts = _mix_parts(mix, lw)
            mix_attrs = (palette[2], palette[7], palette[8], palette[5])
            mx = lx
            for (_, seg), mattr in zip(parts, mix_attrs):
                if seg:
                    _write(screen, curses, y, mx, seg, mattr)
                    mx += len(seg)
            y += 1
            if y < body_top + left_h - 1:
                legend = " · ".join(label for label, _ in parts)
                _write(screen, curses, y, lx, legend, dim_attr, width=lw)
        else:
            y += 1
            _write(screen, curses, y, lx, "No breakdown available", dim_attr, width=lw)

    # --- RIGHT PANE: All Streak Runs + Momentum Footer ---
    runs = state.displayed_runs()
    _box(
        screen,
        curses,
        right_y,
        right_x,
        right_h,
        right_w,
        f"ALL STREAK RUNS ({len(runs)})",
        right_title=f"sort: [{state.sort_mode}]",
        border_attr=border_attr,
        title_attr=title_attr,
        right_attr=dim_attr,
    )
    rx = right_x + 2
    rw = right_w - 4
    footer_lines = 3 if right_h >= 10 else 0
    list_top = right_y + 2
    list_bottom = right_y + right_h - 1 - footer_lines
    capacity = max(0, list_bottom - list_top)

    if runs and capacity:
        start = max(0, min(len(runs) - capacity, state.selected_run_index - capacity + 1))
        visible_runs = runs[start : start + capacity]
        gaps = dict(zip(analysis.runs, analysis.gaps_before))
        dates_map = {run: _run_dates(run, ref_year) for run in visible_runs}
        date_col = max(15, max(len(d) for d in dates_map.values()))
        # Fixed columns: "▸ "(2) + days(4) + "  "(2) + bar(bar_w) + "  "(2) + dates(date_col) + "  "(2) + note
        bar_w = max(5, min(12, rw - (2 + 4 + 2 + 2 + date_col + 2 + 12)))
        header_line = f"  {'DAYS':>4}  {'BAR':<{bar_w}}  {'DATES':<{date_col}}  NOTE"
        _write(screen, curses, right_y + 1, rx, header_line, dim_attr, width=rw)

        for offset, run in enumerate(visible_runs):
            row_y = list_top + offset
            index = start + offset
            selected = index == state.selected_run_index
            days_txt = f"{_run_days(run, analysis):>4}"
            ratio = run.length / stats.longest.length if stats.longest else 0.0
            bar_txt = _bar(ratio, bar_w)
            dates_txt = f"{dates_map[run]:<{date_col}}"
            note_txt = _run_tags(run, analysis, gaps[run])
            note_w = max(0, rw - (2 + 4 + 2 + bar_w + 2 + date_col + 2))
            note_clipped = _clip(note_txt, note_w)

            if selected:
                full = f"▸ {days_txt}  {bar_txt}  {dates_txt}  {note_clipped}"
                padded = full + " " * max(0, rw - _text_width(full))
                _write(screen, curses, row_y, rx, padded, curses.A_REVERSE, width=rw)
            else:
                if run == stats.current:
                    accent = cur_attr
                    bar_c = cur_bar_attr
                    note_c = cur_bar_attr
                elif run == stats.longest:
                    accent = palette[7] | curses.A_BOLD
                    bar_c = palette[7]
                    note_c = palette[7]
                else:
                    accent = curses.A_BOLD
                    bar_c = palette[2]
                    note_c = dim_attr
                cx = rx
                _write(screen, curses, row_y, cx, "  ")
                cx += 2
                _write(screen, curses, row_y, cx, days_txt, accent)
                cx += len(days_txt) + 2
                _write(screen, curses, row_y, cx, bar_txt, bar_c)
                cx += bar_w + 2
                _write(screen, curses, row_y, cx, dates_txt)
                cx += date_col + 2
                if note_clipped:
                    _write(screen, curses, row_y, cx, note_clipped, note_c, width=note_w)
    elif capacity:
        _write(screen, curses, right_y + 1, rx, "No streaks yet", dim_attr, width=rw)

    if footer_lines:
        fy = right_y + right_h - 4
        _write(screen, curses, fy, rx, "─" * rw, border_attr)
        momentum_line = (
            f"30d pace: {_momentum(analysis)} · Active: {stats.active_days}/{analysis.window_days}d"
            f" ({analysis.active_rate:.0%})"
        )
        peak_line = f"{_peak(analysis)} · Median: {analysis.median_streak:g}d"
        if analysis.avg_gap is not None:
            peak_line += f" · Avg gap: {analysis.avg_gap:.1f}d"
        _write(screen, curses, fy + 1, rx, momentum_line, palette[7], width=rw)
        _write(screen, curses, fy + 2, rx, peak_line, dim_attr, width=rw)


def _draw_calendar(screen, curses, state: TuiState, palette: tuple[int, ...]) -> None:
    rows, cols = screen.getmaxyx()
    border_attr = palette[0] | curses.A_DIM
    dim_attr = palette[0] | curses.A_DIM
    title_attr = curses.A_BOLD | palette[7]
    box_w = cols - 2
    cal_y = 2
    compact_cal = rows < 19
    cal_h = 10 if compact_cal else 11
    _box(
        screen,
        curses,
        cal_y,
        1,
        cal_h,
        box_w,
        "CONTRIBUTION CALENDAR",
        right_title="←↓↑→ scrub day",
        border_attr=border_attr,
        title_attr=title_attr,
        right_attr=dim_attr,
    )

    sunday, weeks = _calendar_viewport(state, (box_w - 10) // 2)
    first = state.effective_window_start.toordinal()
    last = state.history.today.toordinal()
    highlight = state.highlighted_run
    previous_month = None
    label_end = 0
    grid_x = 8
    for week in range(weeks):
        week_start = sunday + week * 7
        if week_start <= last:
            first_in_week = date.fromordinal(max(week_start, first))
            last_in_week = date.fromordinal(min(week_start + 6, last))
            month = first_in_week if week == 0 else last_in_week
            month_x = grid_x + week * 2
            if month.month != previous_month and month_x >= label_end:
                _write(screen, curses, cal_y + 1, month_x, f"{month:%b}", dim_attr)
                previous_month = month.month
                label_end = month_x + 4
        for offset in range(7):
            ordinal = week_start + offset
            if not first <= ordinal <= last:
                continue
            day = date.fromordinal(ordinal)
            count = state.history.counts.get(day, 0)
            level = sum(count >= threshold for threshold in (1, 3, 6, 10))
            if count == 0:
                attr = dim_attr
                glyph = "·"
            else:
                attr = palette[level] | (curses.A_BOLD if level == 4 else 0)
                glyph = "■"
            if highlight and highlight.start <= day <= highlight.end:
                glyph = "◆"
                attr = palette[7] | curses.A_BOLD
            if day == state.cursor_date:
                attr |= curses.A_REVERSE
            _write(screen, curses, cal_y + 2 + offset, grid_x + week * 2, glyph, attr)

    for offset, name in enumerate(("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")):
        label = name if offset in (1, 3, 5) else "   "
        _write(screen, curses, cal_y + 2 + offset, 3, label, dim_attr)

    legend_y = cal_y + cal_h - 1 if compact_cal else cal_y + 9
    legend_text = " · 0  ■ activity  ◆ streak " if compact_cal else "· 0  ■ activity  ◆ selected streak"
    _write(screen, curses, legend_y, 3, legend_text, dim_attr)
    if first < sunday or last >= sunday + 7 * weeks:
        visible_start = date.fromordinal(max(first, sunday))
        visible_end = date.fromordinal(min(last, sunday + 7 * weeks - 1))
        dates = f"{visible_start:%b %d, %Y} → {visible_end:%b %d, %Y}"
        if compact_cal:
            dates = f" {dates} "
        _write(screen, curses, legend_y, box_w - len(dates) - 1, dates, dim_attr)

    insp_y = cal_y + cal_h
    insp_h = 4 if insp_y + 4 <= rows - 2 else 3
    if insp_y + insp_h <= rows - 2:
        _box(
            screen,
            curses,
            insp_y,
            1,
            insp_h,
            box_w,
            "SELECTED DAY",
            border_attr=border_attr,
            title_attr=title_attr,
        )
        summary = wrap(state.describe_cursor_day(), width=max(10, box_w - 4), max_lines=insp_h - 2)
        for index, line in enumerate(summary):
            _write(screen, curses, insp_y + 1 + index, 3, line, curses.A_BOLD if index == 0 else 0)

    summary_y = insp_y + insp_h
    if summary_y < rows - 2:
        analysis = state.insights
        stats = analysis.stats
        _write(
            screen,
            curses,
            summary_y,
            2,
            "  ·  ".join(
                f"{label}: {_run_days(run, analysis)}"
                for label, run in (
                    ("Current", stats.current),
                    ("Previous", stats.previous),
                    ("Longest", stats.longest),
                )
            ),
            dim_attr,
        )


def _draw(screen, curses, state: TuiState, palette: tuple[int, ...], days: int | None) -> None:
    screen.erase()
    rows, cols = screen.getmaxyx()
    border_attr = palette[0] | curses.A_DIM
    dim_attr = palette[0] | curses.A_DIM
    if rows < 18 or cols < 60:
        _write(screen, curses, 0, 0, "Terminal too small (min 60×18)")
    else:
        for label, tab, x in ((" [1] Insights ", "insights", 1), (" [2] Calendar ", "calendar", 16)):
            attr = (
                (palette[7] | curses.A_REVERSE | curses.A_BOLD)
                if tab == state.active_tab
                else dim_attr
            )
            _write(screen, curses, 0, x, label, attr)

        if state.all_time:
            scope = "ALL"
        elif days is not None:
            scope = f"{days}d"
        elif state.insights.window_days > 365:
            scope = f"{state.insights.window_days}d"
        else:
            scope = "1Y"
        status, _ = _status(state.insights)
        status_style = (
            palette[5]
            if state.insights.stats.at_risk
            else (palette[2] if state.insights.stats.current else dim_attr)
        )
        right_meta = f"@{state.history.login} · [{scope}] · {status}"
        meta_x = max(32, cols - _text_width(right_meta) - 2)
        prefix = f"@{state.history.login} · [{scope}] · "
        _write(screen, curses, 0, meta_x, prefix, palette[7] | curses.A_BOLD)
        _write(
            screen,
            curses,
            0,
            meta_x + _text_width(prefix),
            status,
            status_style | curses.A_BOLD,
        )
        _write(screen, curses, 1, 1, "─" * (cols - 2), border_attr)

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
        sep = " " if cols < 68 else "  "
        parts = (
            ("↑↓←→ Move", "[/] Runs") if calendar else ("↑↓ Select", "s Sort")
        ) + ("↵ Jump", "u User", "a Scope", "r Refresh", "q Quit")
        keys = sep.join(parts)
        _write(screen, curses, rows - 1, 1, keys, dim_attr)
        if state.status_message:
            msg_attr = palette[6] if state.status_message.startswith("Error:") else palette[7]
            _write(screen, curses, rows - 2, 1, state.status_message, msg_attr)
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
