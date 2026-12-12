from dataclasses import replace
from datetime import date, datetime, timedelta
from unittest.mock import Mock, call

import pytest

from ghstreak import ContributionHistory, ContributionMix, UserNotFoundError, calculate_insights
from ghstreak.tui import TuiState, _calendar_viewport, _draw, _palette, run_tui

TODAY = date(2026, 12, 11)
DAY = timedelta(days=1)
NOW = datetime(2026, 12, 11, 19, 45)


@pytest.fixture
def curses():
    return pytest.importorskip("curses")


@pytest.fixture
def history():
    start = TODAY - 364 * DAY
    counts = {TODAY - offset * DAY: 7 for offset in (1, 2, 10, 11, 12, 20, 21, 22, 345)}
    return ContributionHistory("Octocat", counts, TODAY, start, TODAY, False, ContributionMix(63))


def test_sorting_selection_and_two_way_tab_jumps(history):
    state = TuiState(history)
    current, previous, older, oldest = state.insights.runs
    assert state.active_tab == "insights"
    assert state.highlighted_run == state.selected_run() == current
    assert state.cursor_date == TODAY
    assert state.displayed_runs() == [current, previous, older, oldest]

    state.move_run_selection(1)
    assert state.selected_run() == state.highlighted_run == previous
    state.toggle_sort()
    assert state.displayed_runs() == [previous, older, current, oldest]
    assert state.selected_run() == previous
    assert state.selected_run_index == 0
    state.move_run_selection(-50)
    assert state.selected_run() == previous
    state.move_run_selection(50)
    assert state.selected_run() == oldest
    state.jump_to_selected_run_calendar()
    assert state.active_tab == "calendar"
    assert state.cursor_date == oldest.end
    assert state.highlighted_run == oldest
    state.jump_adjacent_run(1)
    assert state.cursor_date == older.end
    state.jump_to_cursor_run_insights()
    assert state.active_tab == "insights"
    assert state.selected_run() == state.highlighted_run == older
    state.toggle_sort()
    assert state.selected_run_index == 2


def test_calendar_navigation_uses_github_grid_orientation(history):
    fetcher = Mock()
    state = TuiState(history)
    for key, offset in [("2", 0), ("left", 7), ("up", 8), ("down", 7), ("right", 0)]:
        assert state.handle_key(key, fetcher=fetcher)
        assert state.active_tab == "calendar"
        assert state.cursor_date == TODAY - offset * DAY
    for key, offset in [("[", 1), ("p", 10), ("]", 1), ("n", 1)]:
        state.handle_key(key, fetcher=fetcher)
        assert state.cursor_date == TODAY - offset * DAY
    state.move_cursor_days(-1000)
    assert state.cursor_date == history.window_start
    state.handle_key("enter", fetcher=fetcher)
    assert state.active_tab == "calendar"
    state.move_cursor_days(1000)
    assert state.cursor_date == TODAY
    state.handle_key("tab", fetcher=fetcher)
    assert state.active_tab == "insights"
    state.handle_key("j", fetcher=fetcher)
    assert state.selected_run_index == 1
    state.handle_key("k", fetcher=fetcher)
    state.handle_key("enter", fetcher=fetcher)
    assert state.active_tab == "calendar"
    state.handle_key("1", fetcher=fetcher)
    assert state.active_tab == "insights"
    assert state.handle_key("escape", fetcher=fetcher)
    assert not state.handle_key("q", fetcher=fetcher)
    fetcher.assert_not_called()


def test_inspector_reports_at_risk_active_break_and_inactive_days(history):
    state = TuiState(history)
    state.update_history(history, now=NOW)
    assert (
        state.describe_cursor_day() == "Fri, Dec 11, 2026 · 0 contributions · at risk (4h 15m left)"
    )
    state.move_cursor_days(-1)
    assert state.run_for_date(state.cursor_date) == (state.insights.stats.current, 2)
    assert state.describe_cursor_day() == (
        "Thu, Dec 10, 2026 · 7 contributions · day 2 of 2d current streak"
    )
    state.move_cursor_days(-8)
    assert state.describe_cursor_day() == "Wed, Dec 2, 2026 · 0 contributions · broke 3d streak"
    state.move_cursor_days(1)
    assert state.describe_cursor_day() == "Thu, Dec 3, 2026 · 0 contributions"


def test_history_update_keeps_selection_on_a_growing_run_and_cursor_clamped(history):
    state = TuiState(history)
    newest = state.selected_run()
    updated = replace(history, counts={**history.counts, TODAY: 1})
    state.update_history(updated)
    assert state.selected_run().start == newest.start
    assert state.selected_run().end == TODAY
    assert state.describe_cursor_day().endswith("1 contribution · day 3 of 3d current streak")
    state.move_cursor_days(-300)
    state.update_history(replace(updated, window_start=TODAY - 30 * DAY))
    assert state.cursor_date == TODAY - 30 * DAY
    assert state.selected_run() == state.insights.stats.current


def test_empty_history_navigation_has_no_selection():
    history = ContributionHistory("Ghost", {}, date.min, date.min, date.min, True)
    state = TuiState(history, calculate_insights({}, today=date.min))
    assert state.highlighted_run is None
    assert state.displayed_runs() == []
    assert state.selected_run() is None
    state.move_run_selection(2)
    state.toggle_sort()
    state.jump_to_selected_run_calendar()
    assert state.active_tab == "insights"
    state.switch_tab("calendar")
    state.jump_to_cursor_run_insights()
    state.jump_adjacent_run(1)
    state.move_cursor_days(-1)
    assert state.active_tab == "calendar"
    assert state.cursor_date == date.min
    assert _calendar_viewport(state, 10) == (0, 1)


def test_user_prompt_edit_cancel_failure_and_success(history):
    state = TuiState(history, all_time=True)
    target = replace(history, login="New-Octocat", counts={})
    fetcher = Mock(side_effect=[UserNotFoundError("GitHub user not found."), target])
    for key in ("u", "a", "backspace", "q", "escape"):
        assert state.handle_key(key, fetcher=fetcher)
    assert not state.prompt_mode
    assert not state.prompt_buffer
    fetcher.assert_not_called()
    for key in ("u", " ", "enter"):
        assert state.handle_key(key, fetcher=fetcher)
    assert not state.prompt_mode
    assert state.status_message == ""
    fetcher.assert_not_called()

    loading = []
    for key in ("u", "b", "a", "d", "enter"):
        state.handle_key(key, fetcher=fetcher, on_loading=loading.append)
    assert loading == ["Loading all-time…"]
    assert state.status_message == "Error: GitHub user not found."
    assert state.history == history
    assert not state.prompt_mode

    state.move_run_selection(1)
    state.move_cursor_days(-31)
    for key in ("u", *" @New-Octocat ", "enter"):
        state.handle_key(key, fetcher=fetcher)
    assert fetcher.call_args.args == ("New-Octocat",)
    assert state.history == target and state.all_time
    assert state.selected_run_index == 0
    assert state.highlighted_run is None
    assert state.cursor_date == target.today
    assert state.status_message == "Loaded @New-Octocat"
    assert fetcher.call_args_list == [
        call("bad", days=None, all_time=True),
        call("New-Octocat", days=None, all_time=True),
    ]


def test_toggle_and_refresh_restore_days_and_keep_scope_on_error(history):
    state = TuiState(history)
    fetcher = Mock(side_effect=[ValueError("bad window"), history, history, history])
    state.handle_key("a", fetcher=fetcher, days=90)
    assert state.status_message == "Error: bad window"
    assert not state.all_time
    state.handle_key("a", fetcher=fetcher, days=90)
    assert state.all_time
    state.handle_key("r", fetcher=fetcher, days=90)
    assert state.all_time
    state.handle_key("a", fetcher=fetcher, days=90)
    assert not state.all_time
    assert fetcher.call_args_list == [
        call("Octocat", days=None, all_time=True),
        call("Octocat", days=None, all_time=True),
        call("Octocat", days=None, all_time=True),
        call("Octocat", days=90, all_time=False),
    ]


@pytest.mark.parametrize("width", [5, 10, 52, 80])
def test_calendar_pans_to_cursor_in_any_viewport(history, width):
    state = TuiState(history)
    initial, _ = _calendar_viewport(state, width)
    for delta in (-365, 85, 210, 80):
        state.move_cursor_days(delta)
        start, weeks = _calendar_viewport(state, width)
        assert start % 7 == 0
        assert start <= state.cursor_date.toordinal() < start + weeks * 7
        assert weeks <= width
    assert _calendar_viewport(state, width)[0] == initial


class Screen:
    def __init__(self, rows, cols):
        self.rows, self.cols = rows, cols
        self.writes = []

    def getmaxyx(self):
        return self.rows, self.cols

    def erase(self):
        self.writes.clear()

    def addstr(self, y, x, value, attr):
        assert 0 <= y < self.rows
        assert 0 <= x < x + len(value) < self.cols
        self.writes.append((y, x, value, attr))

    def refresh(self):
        pass

    def content(self):
        return " ".join(value for _, _, value, _ in self.writes)


@pytest.mark.parametrize(("rows", "cols"), [(18, 60), (24, 76), (18, 88), (19, 88), (24, 120)])
def test_both_views_draw_at_supported_terminal_sizes(history, rows, cols, curses):
    state = TuiState(history)
    screen = Screen(rows, cols)
    _draw(screen, curses, state, (0,) * 9, None)
    for text in (
        "[1] Insights",
        "[2] Calendar",
        "ALL STREAK RUNS",
        "WHERE STREAKS BREAK",
        "q Quit",
    ):
        assert text in screen.content()
    state.jump_to_selected_run_calendar()
    _draw(screen, curses, state, (0,) * 9, None)
    assert "SELECTED DAY" in screen.content()
    assert "current streak" in screen.content()
    assert "q Quit" in screen.content()
    highlighted = [(value, attr) for _, _, value, attr in screen.writes if value == "◆"]
    assert len(highlighted) == 2
    assert sum(bool(attr & curses.A_REVERSE) for _, attr in highlighted) == 1


def test_wide_insights_render_keeps_pace_tags_and_dates_unclipped(history, curses):
    state = TuiState(history)
    screen = Screen(24, 100)
    _draw(screen, curses, state, (0,) * 9, None)
    rendered = screen.content()
    assert "2 days" in rendered
    assert "/ 3d best" in rendered
    assert "2d to beat best" in rendered
    assert "Dec 09 → Dec 10" in rendered
    assert "at risk" in rendered
    assert "Nov 29 → Dec 01" in rendered
    assert "★ best" in rendered


def test_wrapper_handles_resize_and_curses_edge_writes(history, monkeypatch, curses):
    screen = Screen(10, 40)
    original = screen.addstr
    screen.timeout = Mock()
    writes = []

    def write(y, x, value, attr):
        writes.append(value)
        if "WHERE STREAKS BREAK" in value:
            raise curses.error("edge")
        return original(y, x, value, attr)

    keys = iter([curses.KEY_RESIZE, "2", "q"])

    def get_wch():
        key = next(keys)
        if key == curses.KEY_RESIZE:
            screen.rows, screen.cols = 18, 60
        return key

    screen.addstr = write
    screen.get_wch = get_wch
    monkeypatch.setattr(curses, "wrapper", lambda callback: callback(screen))
    monkeypatch.setattr(curses, "curs_set", Mock(side_effect=curses.error("unsupported")))
    monkeypatch.setattr(curses, "has_colors", lambda: False)
    assert run_tui(history, fetcher=Mock()) == 0
    assert "Terminal too small (min 60×18)" in writes
    assert "WHERE STREAKS BREAK" in writes
    assert any("SELECTED DAY" in value for value in writes)


@pytest.mark.parametrize("colors", [8, 256])
def test_palette_handles_and_uses_available_color_modes(monkeypatch, colors, curses):
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setattr(curses, "has_colors", lambda: True)
    monkeypatch.setattr(curses, "COLORS", colors, raising=False)
    monkeypatch.setattr(curses, "COLOR_PAIRS", 64, raising=False)
    monkeypatch.setattr(curses, "use_default_colors", Mock())
    init_pair = Mock()
    monkeypatch.setattr(curses, "init_pair", init_pair)
    monkeypatch.setattr(curses, "color_pair", lambda index: index)
    assert _palette(curses) == tuple(range(1, 10))
    assert init_pair.call_args_list[0] == call(1, 240 if colors == 256 else curses.COLOR_WHITE, -1)
    monkeypatch.setenv("NO_COLOR", "1")
    assert _palette(curses) == (0,) * 9
