import re
from datetime import date, datetime, timedelta

import pytest

from ghstreak import ContributionMix, calculate_insights, format_coach
from ghstreak.coach import _text_width, format_countdown

TODAY = date(2026, 12, 11)
DAY = timedelta(days=1)
ANSI = re.compile(r"\x1b\[[0-9;]*m")


@pytest.mark.parametrize(
    ("seconds", "label"),
    [
        (15300, "4h 15m"),
        (3600, "1h 0m"),
        (3599, "59m"),
        (60, "1m"),
        (59, "<1m"),
        (1, "<1m"),
        (0, "0m"),
        (-1, "0m"),
    ],
)
def test_countdown(seconds, label):
    assert format_countdown(seconds) == label


def test_active_dashboard_includes_record_weekday_and_mix():
    counts = {TODAY: 2, TODAY - 3 * DAY: 4, TODAY - 4 * DAY: 3, TODAY - 5 * DAY: 4}
    insights = calculate_insights(
        counts,
        today=TODAY,
        window_start=TODAY - 59 * DAY,
        history_complete=False,
        mix=ContributionMix(8, 2, 2, 1),
    )
    card = format_coach("octocat", insights, color=False)
    for label in (
        "@octocat · last 60d",
        "● ACTIVE · 2 today",
        "1 day / 3d best",
        "33%",
        "3d to beat best",
        "4/60d · 7%",
        "Median streak: 2d",
        "Peak: 4 on Dec 08",
        "Wed",
        "⚠ 1/1 breaks on Wed",
        "Commits 62% · PRs 15%",
        "Rev 15% · Iss 8%",
        "Previous: 3d",
        "Longest: 3d",
        "Total runs: 2",
        "Avg gap: 2.0d",
        "Recent & Record Streaks",
        "2026-12-06–2026-12-08",
        "★ best",
    ):
        assert label in card
    assert card.count("2026-12-06–2026-12-08") == 1
    assert "\x1b" not in card


def test_at_risk_personal_best_and_truncation():
    insights = calculate_insights(
        {TODAY - DAY: 7},
        today=TODAY,
        history_complete=False,
        now=datetime(2026, 12, 11, 19, 45),
    )
    card = format_coach("octocat", insights, color=False)
    assert "▲ AT RISK · 4h 15m left" in card
    assert "★ Personal best!" in card
    assert "at risk · ★ best" in card
    assert "1+ days / 1+d best" in card
    assert "No recorded breaks" in card


def test_missing_countdown_and_mix_are_graceful():
    insights = calculate_insights({TODAY - DAY: 1}, today=TODAY, mix=ContributionMix())
    card = format_coach("octocat", insights, color=False)
    assert "▲ AT RISK" in card
    assert "left" not in card
    assert "No mix data" in card
    assert "all-time" in card


def test_empty_dashboard():
    card = format_coach("octocat", calculate_insights({}, today=TODAY), color=False)
    assert "○ INACTIVE" in card
    assert "0 days" in card
    assert "Commit today to start" in card
    assert "No mix data" in card
    assert "No streaks yet" in card


def test_multi_year_peak_includes_year():
    insights = calculate_insights(
        {date(2024, 3, 3): 19, TODAY: 2},
        today=TODAY,
        window_start=date(2024, 1, 1),
    )
    card = format_coach("octocat", insights, color=False)
    assert "Peak: 19 on Mar 03, 2024" in card


@pytest.mark.parametrize(
    ("requested", "expected"),
    [
        (40, 64),
        (64, 64),
        (65, 65),
        (76, 76),
        (95, 95),
        (96, 96),
        (120, 96),
    ],
)
def test_card_borders_align_in_every_color_and_width(requested, expected):
    counts = {TODAY - offset * DAY: 3 for offset in (0, 1, 3, 13, 14, 15, 21, 35, 48)}
    insights = calculate_insights(counts, today=TODAY, mix=ContributionMix(21, 2, 2, 2))
    login = "界" * 39
    colored = format_coach(login, insights, color=True, width=requested)
    plain = format_coach(login, insights, color=False, width=requested)
    assert "\x1b" in colored
    assert ANSI.sub("", colored) == plain
    lines = plain.splitlines()
    assert len(lines) == 24
    assert all(_text_width(line) == expected and line[-1] in "╮│┤╯" for line in lines)
    assert "all-time" in lines[1]
    assert "\x1b" not in plain
