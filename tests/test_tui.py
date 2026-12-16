import asyncio
from dataclasses import replace
from datetime import date, datetime, timedelta
from threading import Event
from unittest.mock import Mock, call

import pytest
from textual.widgets import DataTable, Input

from ghstreak import ContributionHistory, ContributionMix, UserNotFoundError, calculate_insights
from ghstreak.tui import StreakStudioApp, TuiState, UserSwitcher, _calendar_viewport, run_tui

TODAY = date(2026, 12, 11)
DAY = timedelta(days=1)
NOW = datetime(2026, 12, 11, 19, 45)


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


@pytest.mark.parametrize("size", [(110, 28), (72, 22), (90, 25)])
def test_studio_layout_and_tabs(history, size):
    async def exercise():
        app = StreakStudioApp(history, fetcher=Mock())
        async with app.run_test(size=size) as pilot:
            assert app.focused is app.table
            assert app.table.cursor_type == "row"
            assert app.table.row_count == 4
            assert app.table.get_row_at(0)[2].plain == "Dec 09 → Dec 10"
            assert app.table.get_row_at(0)[3].plain == "at risk"
            assert "★ best" in app.table.get_row_at(1)[3].plain
            assert "░" not in app.table.get_row_at(0)[1].plain
            assert not app.table.show_horizontal_scrollbar
            left = app.insights_card.region
            right = app.query_one("#runs").region
            if size[0] >= 90:
                assert left.right < right.x and left.y == right.y
            else:
                assert left.bottom < right.y and left.x == right.x
            assert "WHERE STREAKS BREAK" in app.insights_card.render().plain
            await pilot.press("2")
            assert app.focused is app.calendar
            assert "◆ selected streak" in app.calendar.render().plain
            assert app.calendar.render().plain.count("◆") == 3
            await pilot.press("1")
            assert app.state.active_tab == "insights"
            await pilot.press("tab")
            assert app.state.active_tab == "calendar"
            await pilot.press("tab", "q")
        assert app.return_value == 0

    asyncio.run(exercise())


def test_sorting_jumps_and_selection_survive_resize(history):
    async def exercise():
        app = StreakStudioApp(history, fetcher=Mock())
        async with app.run_test(size=(110, 28)) as pilot:
            await pilot.press("down", "s")
            assert app.state.sort_mode == "longest"
            assert app.state.selected_run_index == app.table.cursor_row == 0
            await pilot.press("j", "enter")
            assert app.state.active_tab == "calendar"
            run = app.state.insights.runs[2]
            assert app.state.cursor_date == run.end
            assert app.state.highlighted_run == run
            await pilot.resize_terminal(72, 22)
            await pilot.press("n", "enter")
            assert app.state.active_tab == "insights"
            assert app.table.cursor_row == app.state.selected_run_index == 0
            assert app.state.selected_run() == app.state.insights.runs[1]
            assert app.query_one("#cards").has_class("narrow")
            assert app.table.region.y < 22

    asyncio.run(exercise())


@pytest.mark.parametrize("size", [(110, 28), (72, 22)])
def test_scrub_and_hop_calendar(history, size):
    async def exercise():
        app = StreakStudioApp(history, fetcher=Mock())
        async with app.run_test(size=size) as pilot:
            await pilot.press("2")
            for key, offset in [
                ("left", 7),
                ("up", 8),
                ("down", 7),
                ("right", 0),
                ("[", 1),
                ("[", 10),
                ("]", 1),
                ("p", 10),
                ("n", 1),
                ("h", 8),
                ("k", 9),
                ("j", 8),
                ("l", 1),
            ]:
                await pilot.press(key)
                assert app.state.cursor_date == TODAY - offset * DAY
            await pilot.press("[", "[", "[")
            start, weeks = app.calendar.viewport
            assert start <= app.state.cursor_date.toordinal() < start + weeks * 7
            await pilot.press("enter")
            assert app.state.selected_run_index == app.table.cursor_row == 3

    asyncio.run(exercise())


@pytest.mark.parametrize("size", [(60, 27), (60, 20), (44, 27)])
def test_calendar_navigation_keeps_layout_and_scroll_stable(history, monkeypatch, size):
    clock = Mock()
    clock.now.return_value.astimezone.return_value = NOW + DAY
    monkeypatch.setattr("ghstreak.tui.datetime", clock)
    history = replace(history, counts={TODAY - n * DAY: 12 for n in (1, 2, 6, 7, 8, 9)})

    async def exercise():
        app = StreakStudioApp(history, fetcher=Mock())
        async with app.run_test(size=size) as pilot:
            await pilot.press("2")
            grid = app.calendar
            scroll = app.query_one("#calendar")
            inspector = app.query_one("#selected")
            metrics = app.query_one("#metrics")
            baseline = (grid.region, grid.viewport, inspector.region, metrics.region)
            assert not scroll.show_vertical_scrollbar
            assert scroll.scroll_y == 0

            def assert_stable(expected_day, expected_glyph, expected_context):
                assert app.state.cursor_date == expected_day
                assert app.state.highlighted_run == app.state.insights.stats.current
                assert (grid.region, grid.viewport, inspector.region, metrics.region) == baseline
                assert not scroll.show_vertical_scrollbar
                assert scroll.scroll_y == 0
                assert inspector.content_size.height == 2
                x = 4 + 2 * ((expected_day.toordinal() - grid.viewport[0]) // 7)
                y = expected_day.toordinal() % 7 + 1
                assert grid.render_line(y).crop(x, x + 1).text == expected_glyph
                heading = inspector.render_line(0).text.strip()
                if not expected_context:
                    assert heading == "SELECTED DAY"
                elif size[0] >= 60:
                    assert heading == f"SELECTED DAY · {expected_context}"
                else:
                    assert heading.startswith("SELECTED DAY · ")
                    if len(f"SELECTED DAY · {expected_context}") > inspector.content_size.width:
                        assert heading.endswith("…")

            # At-risk today -> green -> green (down) -> plain grey -> today
            await pilot.press("left")
            await pilot.pause()
            assert_stable(TODAY - 7 * DAY, "■", "day 3 of 4d streak")

            await pilot.press("down")
            await pilot.pause()
            assert_stable(TODAY - 6 * DAY, "■", "day 4 of 4d streak")

            await pilot.press("left")
            await pilot.pause()
            assert_stable(TODAY - 13 * DAY, "■", "")

            await pilot.press("right", "up", "right")
            await pilot.pause()
            assert_stable(TODAY, "■", "at risk")

            # Clicking a green block and jumping with `[` also keep layout steady
            green_day = TODAY - 7 * DAY
            gx = 4 + 2 * ((green_day.toordinal() - grid.viewport[0]) // 7)
            gy = green_day.toordinal() % 7 + 1
            assert await pilot.click("#heatmap", offset=(gx, gy))
            await pilot.pause()
            assert_stable(green_day, "■", "day 3 of 4d streak")

            await pilot.press("right", "[")
            await pilot.pause()
            assert_stable(TODAY - DAY, "◆", "day 2 of 2d current streak")

    asyncio.run(exercise())


def test_calendar_up_down_keys_do_not_scroll_short_pane(history):
    history = replace(history, counts={TODAY - n * DAY: 5 for n in (1, 2, 7, 8, 9)})

    async def exercise():
        app = StreakStudioApp(history, fetcher=Mock())
        async with app.run_test(size=(80, 16)) as pilot:
            await pilot.press("2")
            await pilot.pause()
            scroll = app.query_one("#calendar")
            assert scroll.show_vertical_scrollbar
            assert scroll.scroll_y == 0

            for key, offset in [
                ("left", 7),
                ("down", 6),
                ("down", 5),
                ("up", 6),
                ("j", 5),
                ("k", 6),
            ]:
                await pilot.press(key)
                await pilot.pause()
                assert app.state.cursor_date == TODAY - offset * DAY
                assert scroll.scroll_y == 0

    asyncio.run(exercise())


def test_mouse_tabs_rows_and_heatmap(history):
    async def exercise():
        app = StreakStudioApp(history, fetcher=Mock())
        async with app.run_test(size=(110, 28)) as pilot:
            assert await pilot.click(DataTable, offset=(3, 2))
            assert app.state.selected_run_index == 1
            assert await pilot.click("#calendar-tab")
            assert app.state.active_tab == "calendar"
            _, weeks = app.calendar.viewport
            assert await pilot.click("#heatmap", offset=(4 + 2 * (weeks - 1), 5))
            assert app.state.cursor_date == TODAY - DAY
            assert "day 2 of 2d" in app.state.describe_cursor_day()
            assert await pilot.click("#insights-tab")
            assert app.state.active_tab == "insights"

    asyncio.run(exercise())


def test_user_switcher_and_api_recovery(history):
    async def exercise():
        target = replace(history, login="New-Octocat", counts={})
        fetch = Mock(side_effect=[UserNotFoundError("Unknown user"), target])
        app = StreakStudioApp(history, fetcher=fetch)
        async with app.run_test(size=(110, 28)) as pilot:
            await pilot.press("u")
            assert isinstance(app.screen, UserSwitcher)
            await pilot.press("q", "escape")
            assert app.focused is app.table
            await pilot.press("u", "space", "enter")
            fetch.assert_not_called()
            await pilot.press("u", "b", "a", "d", "enter")
            await app.workers.wait_for_complete()
            assert app.state.history == history
            assert app.state.status_message == "Error: Unknown user"
            assert app.query_one("#feedback").display
            await pilot.press("u")
            app.screen.query_one(Input).value = " @New-Octocat "
            await pilot.press("enter")
            await app.workers.wait_for_complete()
            assert app.state.history == target
            assert not app.query_one("#feedback").display
            assert app.query_one("#empty").display
            assert app.table.row_count == 0
            assert fetch.call_args_list == [
                call("bad", days=None, all_time=False),
                call("New-Octocat", days=None, all_time=False),
            ]

    asyncio.run(exercise())


def test_scope_and_refresh_with_custom_window(history):
    async def exercise():
        fetch = Mock(side_effect=[ValueError("bad scope"), history, history, history])
        app = StreakStudioApp(history, days=90, fetcher=fetch)
        async with app.run_test(size=(72, 22)) as pilot:
            for key, expected in [("a", False), ("a", True), ("r", True), ("a", False)]:
                await pilot.press(key)
                await app.workers.wait_for_complete()
                assert app.state.all_time == expected
            assert fetch.call_args_list == [
                call("Octocat", days=None, all_time=True),
                call("Octocat", days=None, all_time=True),
                call("Octocat", days=None, all_time=True),
                call("Octocat", days=90, all_time=False),
            ]

    asyncio.run(exercise())


def test_navigation_during_slow_refresh_and_stale_result(history):
    started, release, finished = Event(), Event(), Event()

    def fetch(login, *, days, all_time):
        if not all_time:
            started.set()
            release.wait(5)
            finished.set()
            return replace(history, counts={})
        return history

    async def exercise():
        app = StreakStudioApp(history, fetcher=fetch)
        async with app.run_test(size=(110, 28)) as pilot:
            try:
                await pilot.press("r")
                assert await asyncio.to_thread(started.wait, 2)
                assert app.state.status_message == "Loading @Octocat…"
                await pilot.press("2", "left")
                assert app.state.cursor_date == TODAY - 7 * DAY
                await pilot.press("a")
                assert app.state.all_time
            finally:
                release.set()
            assert await asyncio.to_thread(finished.wait, 2)
            await pilot.pause()
            assert app.state.history == history

    asyncio.run(exercise())


def test_countdown_updates_without_refetch(history, monkeypatch):
    async def exercise():
        clock = Mock()
        monkeypatch.setattr("ghstreak.tui.datetime", clock)
        clock.now.return_value.astimezone.return_value = NOW
        app = StreakStudioApp(history, fetcher=Mock())
        async with app.run_test():
            assert "4h 15m left" in app.state.describe_cursor_day()
            clock.now.return_value.astimezone.return_value = NOW + timedelta(minutes=1)
            app._tick()
            assert "4h 14m left" in app.state.describe_cursor_day()
            app.fetcher.assert_not_called()

    asyncio.run(exercise())


def test_wrapper_clean_exit(history, monkeypatch):
    studio = Mock()
    studio.return_value.run.return_value = None
    monkeypatch.setattr("ghstreak.tui.StreakStudioApp", studio)
    fetch = Mock()
    assert run_tui(history, fetcher=fetch, days=90) == 0
    studio.assert_called_once_with(history, fetcher=fetch, all_time=False, days=90)
    studio.return_value.run.assert_called_once_with()
