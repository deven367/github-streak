"""Interactive Streak Studio and its terminal-independent controller."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime
from typing import ClassVar, Literal, Optional

from rich.text import Text
from textual import events, on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Grid, Horizontal, Vertical, VerticalScroll
from textual.geometry import Size
from textual.screen import ModalScreen
from textual.widget import Widget
from textual.widgets import DataTable, Footer, Input, Static
from textual.worker import get_current_worker

from .coach import (
    AMBER,
    BLUE,
    GREEN,
    HEADING,
    MUTED,
    RED,
    _hero,
    _mix_lines,
    _momentum,
    _peak,
    _run_cells,
    _run_dates,
    _run_days,
    _run_tags,
    _status,
    _weekday_lines,
    format_countdown,
)
from .github import ContributionHistory, GitHubError
from .streak import Streak, StreakInsights, _seconds_to_midnight, calculate_insights

Tab = Literal["insights", "calendar"]
Fetcher = Callable[..., ContributionHistory]


class TuiState:
    """Manage selection, calendar navigation, and history independently of the UI."""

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

    def update_history(self, history: ContributionHistory, *, now: datetime | None = None) -> None:
        same_login = history.login.casefold() == self.history.login.casefold()
        previous = self.selected_run() if same_login else None
        self.history = history
        clock = now if now is not None and now.date() == history.today else None
        self.insights = self._analyze(history, clock)
        runs = self.displayed_runs()
        if not same_login:
            self.selected_run_index = 0
            self.highlighted_run = (
                self.insights.stats.current
                or self.insights.stats.longest
                or (runs[0] if runs else None)
            )
            self.cursor_date = history.today
            return

        replacement = None
        if previous is not None:
            replacement = next(
                (run for run in runs if run == previous or run.start == previous.start), None
            )
        self._select_run(replacement or self.insights.stats.current or (runs[0] if runs else None))
        self.cursor_date = max(self.effective_window_start, min(history.today, self.cursor_date))

    def cursor_day_parts(self) -> tuple[str, str]:
        day = self.cursor_date
        count = self.history.counts.get(day, 0)
        label_day = f"{day:%a, %b} {day.day}, {day.year}"
        contribs = f"{count} {'contribution' if count == 1 else 'contributions'}"
        summary = f"{label_day} · {contribs}"
        match = self.run_for_date(day)
        if match is not None:
            run, index = match
            label = "current " if run == self.insights.stats.current else ""
            return summary, f"day {index} of {_run_days(run, self.insights)} {label}streak"
        if day == self.history.today and self.insights.stats.at_risk:
            seconds = self.insights.seconds_left_today
            suffix = f" ({format_countdown(seconds)} left)" if seconds is not None else ""
            return summary, f"at risk{suffix}"
        if day < self.history.today:
            for run in self.insights.runs:
                if (day - run.end).days == 1:
                    return summary, f"broke {_run_days(run, self.insights)} streak"
        return summary, ""

    def describe_cursor_day(self) -> str:
        summary, context = self.cursor_day_parts()
        return f"{summary} · {context}" if context else summary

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


class UserSwitcher(ModalScreen[Optional[str]]):
    """Collect a login without sending application shortcuts to the main screen."""

    BINDINGS: ClassVar = [("escape", "cancel", "Cancel")]

    def compose(self) -> ComposeResult:
        with Vertical(id="dialog"):
            yield Static("Switch GitHub user")
            yield Input(placeholder="GitHub username")
            yield Static("Enter  Submit     Esc  Cancel", classes="muted")

    def on_mount(self) -> None:
        self.query_one(Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.dismiss(event.value.strip().lstrip("@").strip() or None)

    def action_cancel(self) -> None:
        self.dismiss(None)


def _split_line(left: Text, right: Text, width: int) -> Text:
    gap = width - left.cell_len - right.cell_len
    return Text.assemble(left, " " * gap if gap > 0 else "\n", right)


class InsightsCard(Widget):
    def __init__(self, state: TuiState) -> None:
        super().__init__(classes="card")
        self.state = state

    def render(self) -> Text:
        insights = self.state.insights
        width = self.content_size.width
        lines = [Text("STREAK & INSIGHTS", HEADING)]
        compact = self.content_size.height < 19 and width >= 48
        if self.content_size.height >= 21:
            lines.append(Text())
        lines.extend(_hero(insights, width))
        if not compact:
            lines.append(Text())
        lines.append(Text("WHERE STREAKS BREAK", HEADING))
        weekdays = _weekday_lines(insights, width)
        if insights.top_break_weekdays:
            weekdays[-1].pad_right(max(0, width - weekdays[-1].cell_len))
            weekdays[-1].stylize(f"{AMBER} on #30271a")
        lines.extend(weekdays)
        mix = insights.mix
        total = Text(f"{mix.total:,} total", MUTED) if mix and mix.total else Text()
        if not compact:
            lines.append(Text())
        lines.append(_split_line(Text("WORK MIX", HEADING), total, width))
        legend = _mix_lines(insights, width)
        if compact and len(legend) == 3:
            legend = [legend[0], Text(" · ", MUTED).join(legend[1:])]
        lines.extend(legend)
        return Text("\n").join(lines)


HEAT_COLORS = ("#21262d", "#0e4429", "#006d32", "#26a641", "#39d353")


class ContributionCalendar(Widget, can_focus=True):
    """The calendar grid uses the same Sunday origin for painting and hit testing."""

    def __init__(self, state: TuiState) -> None:
        super().__init__(id="heatmap")
        self.state = state

    @property
    def viewport(self) -> tuple[int, int]:
        return _calendar_viewport(self.state, (self.content_size.width - 4) // 2)

    def render(self) -> Text:
        state = self.state
        start, weeks = self.viewport
        first = max(start, state.effective_window_start.toordinal())
        last = min(start + weeks * 7 - 1, state.history.today.toordinal())
        labels = Text("    ", MUTED)
        rows = [Text(f"{label:3} ", MUTED) for label in ("", "Mon", "", "Wed", "", "Fri", "")]
        month = None
        selected = state.highlighted_run
        for week in range(weeks):
            sunday = start + week * 7
            month_day = date.fromordinal(min(last, sunday + 6))
            x = 4 + 2 * week
            if (
                month_day.month != month
                and x >= labels.cell_len
                and x + 3 <= self.content_size.width
            ):
                labels.pad_right(x - labels.cell_len)
                labels.append(f"{month_day:%b}")
                month = month_day.month
            for offset, row in enumerate(rows):
                ordinal = sunday + offset
                if not first <= ordinal <= last:
                    row.append("  ")
                    continue
                day = date.fromordinal(ordinal)
                count = state.history.counts.get(day, 0)
                level = sum(count >= threshold for threshold in (1, 4, 8, 12))
                symbol, style = "■", HEAT_COLORS[level]
                if selected and selected.start <= day <= selected.end:
                    symbol, style = "◆", BLUE
                if day == state.cursor_date:
                    style = "reverse bold #f0f6fc"
                row.append(symbol, style)
                row.append(" ")

        legend = Text("Less", MUTED)
        for color in HEAT_COLORS:
            legend.append(" ■", color)
        legend.append(" More  ·  ")
        legend.append("◆ selected streak", BLUE)
        dates = Text(
            f"{date.fromordinal(first):%b %d, %Y} → {date.fromordinal(last):%b %d, %Y}", MUTED
        )
        return Text("\n").join(
            [
                labels,
                *rows,
                *([Text()] if self.content_size.height > 10 else []),
                _split_line(legend, dates, self.content_size.width),
            ]
        )

    def on_click(self, event: events.Click) -> None:
        point = event.get_content_offset(self)
        if point is None or not (1 <= point.y <= 7) or point.x < 4:
            return
        start, weeks = self.viewport
        week = (point.x - 4) // 2
        ordinal = start + week * 7 + point.y - 1
        if (
            week < weeks
            and self.state.effective_window_start.toordinal()
            <= ordinal
            <= self.state.history.today.toordinal()
        ):
            self.state.cursor_date = date.fromordinal(ordinal)
            self.app.update_day()


class DayInspector(Widget):
    """Constant two-line selected-day summary that truncates cleanly at any width."""

    def __init__(self, state: TuiState) -> None:
        super().__init__(classes="card", id="selected")
        self.state = state

    def render(self) -> Text:
        summary, context = self.state.cursor_day_parts()
        header = Text("SELECTED DAY", HEADING)
        if context:
            header.append(" · ", MUTED)
            header.append(context)
        body = Text(summary)
        width = self.content_size.width
        if width > 0:
            header.truncate(width, overflow="ellipsis")
            body.truncate(width, overflow="ellipsis")
        return Text("\n").join([header, body])


class RunsCard(Vertical):
    """Fit the table once Textual has laid out this card, including after a tab change."""

    def on_resize(self) -> None:
        self.app._fit_table()

    def on_show(self) -> None:
        self.app._fit_table()
        if self.app.state.active_tab == "insights" and self.app.reveal_run:
            self.scroll_visible(animate=False)
            self.app.reveal_run = False


class StreakStudioApp(App[int]):
    """Two linked views over one history, with all UI changes on Textual's event loop."""

    TITLE = "Streak Studio"
    ENABLE_COMMAND_PALETTE = False
    BINDINGS: ClassVar = [
        Binding("1", "view('insights')", show=False),
        Binding("2", "view('calendar')", show=False),
        Binding("tab", "switch", "View", key_display="1/2/Tab", priority=True),
        Binding("s", "sort", "Sort"),
        Binding("enter", "jump", "Jump", key_display="Enter", priority=True),
        Binding("u", "user", "User"),
        Binding("a", "scope", "1Y/All"),
        Binding("r", "refresh_history", "Refresh"),
        Binding("q", "close", "Quit"),
    ]
    CSS = """
    Screen {
        background: #0d1117;
        color: #c9d1d9;
    }
    DataTable, VerticalScroll {
        scrollbar-color: #484f58;
        scrollbar-background: #161b22;
        scrollbar-size: 1 1;
    }
    #header {
        height: 3;
        padding: 1 2;
        background: #161b22;
    }
    #header.narrow { padding: 1 0; }
    #header Static { width: auto; height: 1; }
    .tab { padding: 0 1; color: #8b949e; text-style: bold; }
    .tab:hover { background: #30363d; color: #58a6ff; }
    .tab.active { background: #1f6feb; color: #ffffff; }
    #header #login { width: 1fr; padding: 0 1; text-style: bold; }
    #scope { color: #58a6ff; background: #172b44; margin-right: 2; }
    #feedback { height: auto; padding: 0 2; background: #161b22; }
    #insights, #calendar { padding: 0 1; }
    #cards {
        grid-size: 2 1;
        grid-columns: 2fr 3fr;
        grid-gutter: 1;
        min-height: 21;
    }
    #cards.narrow {
        grid-size: 1 2;
        grid-columns: 1fr;
        grid-rows: 18 18;
        height: 37;
    }
    #cards.tiny {
        grid-rows: 22 18;
        height: 41;
    }
    .card {
        padding: 0 1;
        border: round #30363d;
        background: #161b22;
    }
    .card:focus-within { border: round #58a6ff; }
    #run-title { height: 2; }
    #empty { height: 1fr; }
    DataTable, DataTable:focus {
        height: 1fr;
        background: #161b22;
        background-tint: transparent;
        color: #c9d1d9;
    }
    DataTable > .datatable--header, DataTable:focus > .datatable--header {
        color: #8b949e;
        background: #0d1117;
        background-tint: transparent;
    }
    DataTable > .datatable--hover { background: #212d3b; }
    DataTable > .datatable--cursor, DataTable:focus > .datatable--cursor {
        background: #19365a;
        color: #f0f6fc;
    }
    #summary { height: auto; border-top: solid #30363d; }
    #calendar-card { height: auto; padding: 1 1 0 1; }
    #calendar-title { height: 1; }
    #calendar-title Static { width: auto; }
    #calendar-title .muted { dock: right; }
    #heatmap { height: 11; margin-top: 1; }
    #selected { height: 4; padding: 0 1; margin-top: 1; }
    #metrics { height: 1; margin-top: 1; text-align: center; }
    #calendar.compact #calendar-card { padding: 0 1; }
    #calendar.compact #heatmap { height: 10; margin: 0; }
    #calendar.compact #selected { border: none; height: 2; margin: 0; padding: 0 1; }
    #calendar.compact #metrics { margin: 0; }
    .muted { color: #8b949e; }
    UserSwitcher { align: center middle; background: #010409 70%; }
    #dialog {
        width: 48; max-width: 95%; height: auto;
        padding: 1 2; border: round #58a6ff; background: #161b22;
    }
    Input, Input:focus { border: tall #1f6feb; background: #0d1117; }
    Footer, FooterKey { background: #161b22; color: #c9d1d9; }
    FooterKey { margin-right: 1; }
    FooterKey > .footer-key--description { padding: 0 0 0 1; }
    Footer.narrow FooterKey { margin: 0; }
    Footer.narrow FooterKey > .footer-key--key { padding: 0 0 0 1; }
    Footer.narrow FooterKey > .footer-key--description { padding: 0 0 0 1; }
    FooterKey > .footer-key--key { color: #58a6ff; background: #161b22; }
    """

    def __init__(
        self,
        history: ContributionHistory,
        *,
        fetcher: Fetcher,
        all_time: bool = False,
        days: int | None = None,
    ) -> None:
        super().__init__()
        self.state = TuiState(history, all_time=all_time)
        self.fetcher = fetcher
        self.days = days
        self.reveal_run = False
        self._table_width = 0
        self.table = DataTable(
            cursor_type="row", zebra_stripes=False, cursor_foreground_priority="renderable"
        )
        self.calendar = ContributionCalendar(self.state)
        self.day_inspector = DayInspector(self.state)
        self.insights_card = InsightsCard(self.state)

    def compose(self) -> ComposeResult:
        with Horizontal(id="header"):
            yield Static(Text("[1] Insights"), id="insights-tab", classes="tab")
            yield Static(Text("[2] Calendar"), id="calendar-tab", classes="tab")
            yield Static(id="login")
            yield Static(id="scope")
            yield Static(id="status")
        yield Static(id="feedback")
        with VerticalScroll(id="insights"), Grid(id="cards"):
            yield self.insights_card
            with RunsCard(classes="card", id="runs"):
                yield Static(id="run-title")
                yield self.table
                yield Static(id="empty")
                yield Static(id="summary")
        with VerticalScroll(id="calendar"):
            with Vertical(classes="card", id="calendar-card"):
                with Horizontal(id="calendar-title"):
                    yield Static(Text("CONTRIBUTION CALENDAR", HEADING))
                    yield Static(Text("←↑↓→ move  ·  [ ] streak"), classes="muted")
                yield self.calendar
            yield self.day_inspector
            yield Static(id="metrics")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#feedback").display = False
        self._layout_cards(self.size)
        self._update_history_view()
        self._show_tab()
        self.set_interval(60, self._tick)

    def on_resize(self, event: events.Resize) -> None:
        self._layout_cards(event.size)

    def _layout_cards(self, size: Size) -> None:
        self.query_one("#cards").set_class(size.width < 90, "narrow")
        self.query_one("#cards").set_class(size.width < 56, "tiny")
        self.query_one("#header").set_class(size.width < 80, "narrow")
        self.query_one(Footer).set_class(size.width < 90, "narrow")
        self.query_one("#calendar").set_class(size.height < 27, "compact")

    def _tick(self) -> None:
        now = datetime.now().astimezone()
        insights = self.state.insights
        if insights.stats.at_risk:
            seconds = _seconds_to_midnight(now) if self.state.history.today == now.date() else None
            self.state.insights = replace(insights, seconds_left_today=seconds)
        label, accent = _status(self.state.insights)
        self.query_one("#status", Static).update(Text(label, f"bold {accent}"))
        self.update_day()

    def _update_history_view(self) -> None:
        state = self.state
        insights = state.insights
        self.query_one("#login", Static).update(
            Text("@" + state.history.login, overflow="ellipsis", no_wrap=True)
        )
        scope = "ALL" if state.all_time else f"{self.days}d" if self.days else "1Y"
        self.query_one("#scope", Static).update(Text(f"[{scope}]"))
        self.insights_card.refresh()
        gap = f"{insights.avg_gap:.1f}d" if insights.avg_gap is not None else "—"
        self.query_one("#summary", Static).update(
            Text.assemble(
                ("30d pace  ", MUTED),
                (_momentum(insights), GREEN if (insights.momentum_pct or 0) >= 0 else RED),
                ("   ·   Active  ", MUTED),
                f"{insights.active_rate:.0%}\n",
                ("Peak day  ", MUTED),
                (_peak(insights).removeprefix("Peak: "), BLUE),
                ("\nMedian    ", MUTED),
                f"{insights.median_streak:g}d",
                ("   ·   Avg gap  ", MUTED),
                gap,
            )
        )
        stats = insights.stats
        self.query_one("#metrics", Static).update(
            Text.assemble(
                ("Current  ", MUTED),
                (_run_days(stats.current, insights), _status(insights)[1]),
                ("    ·    Previous  ", MUTED),
                _run_days(stats.previous, insights),
                ("    ·    Longest  ", MUTED),
                (_run_days(stats.longest, insights), BLUE),
            )
        )
        self._tick()
        self._table_width = 0
        self._fit_table()

    def _fit_table(self) -> None:
        width = self.query_one("#runs").content_size.width
        if width and width != self._table_width:
            self._fill_table()

    def _fill_table(self) -> None:
        state = self.state
        insights = state.insights
        runs = state.displayed_runs()
        width = self._table_width = self.query_one("#runs").content_size.width
        self.query_one("#run-title", Static).update(
            _split_line(
                Text(f"ALL STREAK RUNS ({len(runs)})", HEADING),
                Text.assemble(("sort: ", MUTED), (f"[{state.sort_mode}]", BLUE)),
                width,
            )
        )
        self.table.display = bool(runs)
        empty = self.query_one("#empty", Static)
        empty.display = not runs
        empty.update(Text("No streaks yet", MUTED))
        self.table.clear(columns=True)
        if not runs:
            return
        gaps = dict(zip(insights.runs, insights.gaps_before))
        days_width = max(4, max(len(_run_days(run, insights)) for run in runs))
        dates_width = max(len(_run_dates(run, state.history.today.year)) for run in runs)
        note_width = max(4, max(len(_run_tags(run, insights, gaps[run])) for run in runs))
        # Four cells have a space on each side. Reserve one more for the scrollbar.
        bar_width = max(2, min(28, width - days_width - dates_width - note_width - 9))
        self.table.add_columns("DAYS".rjust(days_width), "", "DATES", "NOTE")
        for run in runs:
            days, bar, dates, note = _run_cells(run, insights, gaps[run], bar_width)
            days.align("right", days_width)
            self.table.add_row(days, bar, dates, note)
        self.table.move_cursor(row=state.selected_run_index)
        if state.active_tab == "insights" and not isinstance(self.screen, UserSwitcher):
            self.table.focus(scroll_visible=False)

    @on(DataTable.RowHighlighted)
    def _row_changed(self, event: DataTable.RowHighlighted) -> None:
        if event.cursor_row == self.table.cursor_row and self.state.active_tab == "insights":
            delta = event.cursor_row - self.state.selected_run_index
            if delta:
                self.state.move_run_selection(delta)
                self.table.scroll_visible(animate=False)

    @on(DataTable.RowSelected)
    def _open_row(self) -> None:
        self.action_jump()

    def update_day(self) -> None:
        self.calendar.refresh()
        self.day_inspector.refresh()

    def _show_tab(self) -> None:
        tab = self.state.active_tab
        for name in ("insights", "calendar"):
            self.query_one(f"#{name}").display = name == tab
            self.query_one(f"#{name}-tab").set_class(name == tab, "active")
        if tab == "insights":
            self.table.move_cursor(row=self.state.selected_run_index)
            self.table.focus(scroll_visible=False)
        else:
            self.update_day()
            self.calendar.focus()

    @on(events.Click, ".tab")
    def _tab_click(self, event: events.Click) -> None:
        self.action_view("insights" if event.widget.id == "insights-tab" else "calendar")

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool:
        return not isinstance(self.screen, UserSwitcher)

    def action_view(self, tab: str) -> None:
        self.state.switch_tab(tab)
        self._show_tab()
        if tab == "insights":
            self.query_one("#insights").scroll_home(animate=False)

    def action_switch(self) -> None:
        self.state.switch_tab()
        self._show_tab()

    def action_sort(self) -> None:
        if self.state.active_tab == "insights":
            self.state.toggle_sort()
            self._fill_table()
            self.table.scroll_visible(animate=False)

    def action_jump(self) -> None:
        if self.state.active_tab == "insights":
            self.state.jump_to_selected_run_calendar()
        else:
            self.state.jump_to_cursor_run_insights()
            self.reveal_run = self.state.active_tab == "insights"
        self._show_tab()

    def on_key(self, event: events.Key) -> None:
        key = event.character or event.key
        if isinstance(self.screen, UserSwitcher):
            return
        if self.state.active_tab == "calendar" and key in (
            "left",
            "right",
            "up",
            "down",
            "h",
            "j",
            "k",
            "l",
            "[",
            "]",
            "p",
            "n",
        ):
            self.state.handle_key(key, fetcher=self.fetcher)
            self.update_day()
            event.prevent_default()
            event.stop()
        elif self.state.active_tab == "insights" and key in ("j", "k"):
            self.state.handle_key(key, fetcher=self.fetcher)
            self.table.move_cursor(row=self.state.selected_run_index)
            self.table.scroll_visible(animate=False)

    def action_user(self) -> None:
        def submitted(login: str | None) -> None:
            if login:
                self._load(login, self.state.all_time)

        self.push_screen(UserSwitcher(), submitted)

    def action_scope(self) -> None:
        self._load(self.state.history.login, not self.state.all_time)

    def action_refresh_history(self) -> None:
        self._load(self.state.history.login, self.state.all_time)

    def _feedback(self, message: str, color: str) -> None:
        self.state.status_message = message
        feedback = self.query_one("#feedback", Static)
        feedback.update(Text(message, color))
        feedback.display = bool(message)

    def _load(self, login: str, all_time: bool) -> None:
        self._feedback(f"Loading @{login}…", BLUE)
        self._fetch(login, all_time)

    @work(thread=True, exclusive=True)
    def _fetch(self, login: str, all_time: bool) -> None:
        worker = get_current_worker()
        try:
            history = self.fetcher(login, days=None if all_time else self.days, all_time=all_time)
        except (GitHubError, ValueError) as exc:
            if not worker.is_cancelled:
                self.call_from_thread(self._feedback, f"Error: {exc}", RED)
            return
        if not worker.is_cancelled:
            self.call_from_thread(self._loaded, history, all_time)

    def _loaded(self, history: ContributionHistory, all_time: bool) -> None:
        self.state.update_history(history, now=datetime.now().astimezone())
        self.state.all_time = all_time
        self._feedback("", GREEN)
        self.state.status_message = f"Loaded @{history.login}"
        self._update_history_view()

    def action_close(self) -> None:
        self.exit(0)


def run_tui(
    history: ContributionHistory,
    *,
    fetcher: Fetcher,
    all_time: bool = False,
    days: int | None = None,
) -> int:
    """Run Streak Studio and restore the terminal on exit."""
    return StreakStudioApp(history, fetcher=fetcher, all_time=all_time, days=days).run() or 0
