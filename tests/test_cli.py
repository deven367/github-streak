import json
import os
import runpy
import shutil
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest

import ghstreak
from ghstreak import APIError, ContributionHistory, ContributionMix, MissingTokenError, __version__
from ghstreak.cli import main

TODAY = date(2026, 12, 11)
DAY = timedelta(days=1)
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def fetch(monkeypatch):
    stub = Mock(
        return_value=ContributionHistory("Octocat", {}, TODAY, TODAY - 364 * DAY, TODAY, True)
    )
    monkeypatch.setattr("ghstreak.cli.fetch_contribution_history", stub)
    monkeypatch.setattr("ghstreak.cli.find_dotenv", Mock(return_value=""))
    return stub


@pytest.mark.parametrize("flag", ["--help", "-h", "--version"])
def test_help_and_version_exit_successfully_without_fetch(flag, fetch, capsys):
    with pytest.raises(SystemExit) as exc:
        main([flag])

    assert exc.value.code == 0
    output = capsys.readouterr()
    assert not output.err
    if flag == "--version":
        assert output.out == f"ghstreak {__version__}\n"
    else:
        for option in (
            "username",
            "--days",
            "--all-time",
            "--tui",
            "--plain",
            "--json",
            "--version",
        ):
            assert option in output.out
    fetch.assert_not_called()


@pytest.mark.parametrize(
    ("argv", "username", "days", "all_time"),
    [
        ([], None, None, False),
        (["octocat"], "octocat", None, False),
        (["octocat", "--days", "90"], "octocat", 90, False),
        (["--all-time"], None, None, True),
    ],
)
def test_cli_passes_login_and_window_to_client(argv, username, days, all_time, fetch, capsys):
    assert main(argv) == 0
    fetch.assert_called_once_with(username, days=days, all_time=all_time)
    output = capsys.readouterr()
    assert output.out == (
        "GitHub contributions for Octocat\n"
        "Current streak: 0 days\n"
        "Previous streak: none\n"
        "Longest streak: 0 days\n"
    )
    assert not output.err


@pytest.mark.parametrize(
    "argv",
    [
        ["--days", "1", "--all-time"],
        ["--tui", "--plain"],
        ["--tui", "--json"],
        ["--plain", "--json"],
        ["--days", "0"],
        ["--days", "-1"],
        ["--days", "1.5"],
        ["--days"],
        ["--unknown"],
        ["one", "two"],
    ],
)
def test_invalid_cli_arguments_exit_two_without_fetching(argv, fetch, capsys):
    with pytest.raises(SystemExit) as exc:
        main(argv)

    assert exc.value.code == 2
    output = capsys.readouterr()
    assert not output.out
    assert "usage:" in output.err
    assert "error:" in output.err
    fetch.assert_not_called()


def test_text_pluralizes_inclusive_streak_lengths(fetch, capsys):
    counts = {TODAY: 1, TODAY - 2 * DAY: 1, TODAY - 3 * DAY: 1}
    fetch.return_value = ContributionHistory("Octocat", counts, TODAY, TODAY - 3 * DAY, TODAY, True)

    assert main([]) == 0

    output = capsys.readouterr().out
    assert "Current streak: 1 day (2026-12-11 to 2026-12-11)" in output
    assert "Previous streak: 2 days (2026-12-08 to 2026-12-09)" in output
    assert "Longest streak: 2 days (2026-12-08 to 2026-12-09)" in output


def test_text_marks_grace_period_as_at_risk(fetch, capsys):
    counts = {TODAY - DAY: 1, TODAY - 2 * DAY: 2}
    fetch.return_value = ContributionHistory("Octocat", counts, TODAY, TODAY - 2 * DAY, TODAY, True)

    assert main([]) == 0

    output = capsys.readouterr().out
    assert "Current streak: 2 days (2026-12-09 to 2026-12-10) " in output
    assert "(at risk - no contributions yet today)" in output


@pytest.mark.parametrize(("shift", "label"), [(0, "Current"), (2, "Previous")])
def test_text_marks_truncated_runs_and_bounds_longest_streak(fetch, capsys, shift, label):
    end = TODAY - shift * DAY
    start = end - 364 * DAY
    counts = {start + offset * DAY: 1 for offset in range(365)}
    fetch.return_value = ContributionHistory("Octocat", counts, TODAY, start, TODAY, False)

    assert main([]) == 0

    output = capsys.readouterr().out
    assert f"{label} streak: 365+ days ({start} to {end})" in output
    assert f"Longest streak: 365 days ({start} to {end}) (since {start})" in output


def test_json_schema_has_iso_dates_and_nulls_and_uses_reference_today(fetch, capsys):
    counts = {TODAY - DAY: 2, TODAY + DAY: 100}
    fetch.return_value = ContributionHistory(
        "Octocat", counts, TODAY, TODAY - DAY, TODAY, False, ContributionMix(1, 1)
    )

    assert main(["--json"]) == 0

    output = capsys.readouterr()
    assert not output.err
    streak = {"start": "2026-12-10", "end": "2026-12-10", "length": 1}
    data = json.loads(output.out)
    insights = data.pop("insights")
    assert data == {
        "login": "Octocat",
        "current": streak,
        "previous": None,
        "longest": streak,
        "at_risk": True,
        "total_contributions": 2,
        "active_days": 1,
        "window_start": "2026-12-10",
        "window_end": "2026-12-11",
        "history_complete": False,
        "current_truncated": True,
        "previous_truncated": False,
    }
    weekdays = insights.pop("weekdays")
    assert insights == {
        "today_contributions": 0,
        "active_rate": 0.5,
        "median_streak": 1.0,
        "peak_day": "2026-12-10",
        "peak_count": 2,
        "recent_30d_avg": 1.0,
        "window_daily_avg": 1.0,
        "momentum_pct": 0.0,
        "days_to_beat_record": 0,
        "at_personal_best": True,
        "runs_count": 1,
        "mix": {"commits": 1, "pull_requests": 1, "reviews": 0, "issues": 0},
    }
    assert [day["name"] for day in weekdays] == ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    assert weekdays[3] == {
        "weekday": 3,
        "name": "Thu",
        "active_days": 1,
        "total_days": 1,
        "active_rate": 1.0,
        "break_count": 0,
    }


def test_plain_flag_uses_original_text_even_in_a_tty(fetch, monkeypatch, capsys):
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    assert main(["--plain"]) == 0
    assert capsys.readouterr().out.startswith("GitHub contributions for Octocat\n")


@pytest.mark.parametrize("width", [64, 67, 110])
@pytest.mark.parametrize("no_color", [False, True])
def test_default_tty_shows_coach_and_honors_color_and_width(
    fetch, monkeypatch, capsys, no_color, width
):
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr(
        shutil, "get_terminal_size", Mock(return_value=os.terminal_size((width, 24)))
    )
    if no_color:
        monkeypatch.setenv("NO_COLOR", "1")
    else:
        monkeypatch.delenv("NO_COLOR", raising=False)
    assert main([]) == 0
    output = capsys.readouterr().out
    assert ("╭" + "─" * (min(96, width) - 2) + "╮") in output
    assert "@Octocat" in output
    assert ("\x1b" not in output) == no_color


def test_narrow_tty_falls_back_to_plain_text(fetch, monkeypatch, capsys):
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr(shutil, "get_terminal_size", Mock(return_value=os.terminal_size((63, 24))))
    assert main([]) == 0
    output = capsys.readouterr().out
    assert output.startswith("GitHub contributions for Octocat\n")
    assert "╭" not in output


@pytest.mark.parametrize(
    ("stdin_tty", "stdout_tty"), [(False, False), (False, True), (True, False)]
)
def test_tui_requires_an_interactive_terminal_before_fetching(
    fetch, monkeypatch, capsys, stdin_tty, stdout_tty
):
    monkeypatch.setattr(sys, "stdin", Mock(isatty=lambda: stdin_tty))
    monkeypatch.setattr(sys.stdout, "isatty", lambda: stdout_tty)
    assert main(["--tui"]) == 1
    output = capsys.readouterr()
    assert output.err == "Error: --tui requires an interactive terminal.\n"
    assert not output.out
    fetch.assert_not_called()


def test_tui_launches_with_window_and_uses_viewer_for_authenticated_refresh(
    fetch, monkeypatch, capsys
):
    monkeypatch.setattr(sys, "stdin", Mock(isatty=lambda: True))
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    studio = Mock(return_value=0)
    monkeypatch.setattr("ghstreak.cli.run_tui", studio)
    assert main(["--tui", "--days", "45"]) == 0
    fetch.assert_called_once_with(None, days=45, all_time=False)
    assert studio.call_args.args == (fetch.return_value,)
    assert studio.call_args.kwargs["days"] == 45
    assert studio.call_args.kwargs["all_time"] is False
    fetcher = studio.call_args.kwargs["fetcher"]
    fetcher("Octocat", days=None, all_time=True)
    fetch.assert_called_with(None, days=None, all_time=True)
    fetcher("another-user", days=45, all_time=False)
    fetch.assert_called_with("another-user", days=45, all_time=False)
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize(
    "error",
    [APIError("upstream failed"), MissingTokenError("Set a token"), ValueError("bad login")],
)
def test_expected_failures_write_only_concise_stderr_and_return_one(fetch, capsys, error):
    fetch.side_effect = error

    assert main(["--json"]) == 1

    output = capsys.readouterr()
    assert not output.out
    assert output.err == f"Error: {error}\n"


def test_main_loads_dotenv_from_working_directory_without_overriding_env(tmp_path, monkeypatch):
    nested = tmp_path / "nested"
    nested.mkdir()
    (tmp_path / ".env").write_text("GITHUB_TOKEN=from-file\nGH_TOKEN=secondary\n")
    monkeypatch.chdir(nested)
    monkeypatch.setenv("GITHUB_TOKEN", "from-env")
    monkeypatch.setenv("GH_TOKEN", "")
    monkeypatch.delenv("GH_TOKEN")
    monkeypatch.delenv("PYTHON_DOTENV_DISABLED", raising=False)
    fetch = Mock(side_effect=APIError("stop before network"))
    monkeypatch.setattr("ghstreak.cli.fetch_contribution_history", fetch)

    assert main([]) == 1

    assert os.environ["GITHUB_TOKEN"] == "from-env"
    assert os.environ["GH_TOKEN"] == "secondary"


def test_module_entry_point_uses_cli_exit_status(monkeypatch):
    cli_main = Mock(return_value=1)
    monkeypatch.setattr("ghstreak.cli.main", cli_main)

    with pytest.raises(SystemExit) as exc:
        runpy.run_module("ghstreak", run_name="__main__")

    assert exc.value.code == 1
    cli_main.assert_called_once_with()


def test_python_m_ghstreak_version_from_a_fresh_interpreter():
    result = subprocess.run(
        [sys.executable, "-m", "ghstreak", "--version"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert (result.returncode, result.stdout, result.stderr) == (0, f"ghstreak {__version__}\n", "")


@pytest.mark.parametrize(
    "module", ["ghstreak", "ghstreak.streak", "ghstreak.github", "ghstreak.cli"]
)
def test_import_is_silent_and_does_not_load_dotenv_in_a_fresh_process(tmp_path, module):
    shutil.copytree(
        Path(ghstreak.__file__).parent,
        tmp_path / "ghstreak",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    (tmp_path / ".env").write_text("GITHUB_TOKEN=dotenv-token\nGHSTREAK_DOTENV_MARKER=loaded\n")
    env = os.environ.copy()
    for key in ("GITHUB_TOKEN", "GHSTREAK_DOTENV_MARKER", "PYTHON_DOTENV_DISABLED"):
        env.pop(key, None)
    code = (
        "import importlib, os, sys;"
        "importlib.import_module(sys.argv[1]);"
        "assert 'GITHUB_TOKEN' not in os.environ;"
        "assert 'GHSTREAK_DOTENV_MARKER' not in os.environ"
    )

    result = subprocess.run(
        [sys.executable, "-c", code, module],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )

    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")
