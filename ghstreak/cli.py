"""Command-line interface and output formats."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from collections.abc import Sequence
from dataclasses import asdict
from datetime import date, datetime

from dotenv import find_dotenv, load_dotenv

from . import __version__
from .coach import format_coach
from .github import GitHubError, fetch_contribution_history
from .streak import Streak, StreakInsights, StreakStats, calculate_insights, calculate_streaks
from .tui import run_tui


def _positive_int(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("expected a positive integer") from None
    if number < 1:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return number


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ghstreak", description="Show GitHub contribution streaks."
    )
    parser.add_argument(
        "username", nargs="?", help="GitHub username (defaults to authenticated user)"
    )
    window = parser.add_mutually_exclusive_group()
    window.add_argument("--days", metavar="N", type=_positive_int, help="Look back N days")
    window.add_argument(
        "--all-time", action="store_true", help="Look back through contribution history"
    )
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--tui", action="store_true", help="Open interactive Streak Studio")
    output.add_argument("--plain", action="store_true", help="Show the plain-text streak summary")
    output.add_argument("--json", action="store_true", help="Output JSON")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def _plural_days(n: int) -> str:
    return "1 day" if n == 1 else f"{n} days"


def _format_streak(streak: Streak, truncated: bool = False) -> str:
    length = f"{streak.length}+ days" if truncated else _plural_days(streak.length)
    return f"{length} ({streak.start.isoformat()} to {streak.end.isoformat()})"


def format_text(login: str, stats: StreakStats) -> str:
    current = _format_streak(stats.current, stats.current_truncated) if stats.current else "0 days"
    if stats.at_risk:
        current += " (at risk - no contributions yet today)"
    previous = (
        _format_streak(stats.previous, stats.previous_truncated) if stats.previous else "none"
    )
    longest = _format_streak(stats.longest) if stats.longest else "0 days"
    if not stats.history_complete and stats.window_start is not None:
        longest += f" (since {stats.window_start.isoformat()})"
    return "\n".join(
        [
            f"GitHub contributions for {login}",
            f"Current streak: {current}",
            f"Previous streak: {previous}",
            f"Longest streak: {longest}",
        ]
    )


def format_json(login: str, stats: StreakStats, insights: StreakInsights | None = None) -> str:
    data = {"login": login, **asdict(stats)}
    for name in ("current", "previous", "longest"):
        streak = getattr(stats, name)
        if streak is not None:
            data[name]["length"] = streak.length
    if insights is not None:
        data["insights"] = {
            "today_contributions": insights.today_contributions,
            "active_rate": insights.active_rate,
            "median_streak": insights.median_streak,
            "peak_day": insights.peak_day,
            "peak_count": insights.peak_count,
            "recent_30d_avg": insights.recent_30d_avg,
            "window_daily_avg": insights.window_daily_avg,
            "momentum_pct": insights.momentum_pct,
            "days_to_beat_record": insights.days_to_beat_record,
            "at_personal_best": insights.at_personal_best,
            "runs_count": len(insights.runs),
            "mix": asdict(insights.mix) if insights.mix is not None else None,
            "weekdays": [asdict(day) for day in insights.weekdays],
        }
    return json.dumps(data, default=date.isoformat, indent=2)


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.tui and not (sys.stdin.isatty() and sys.stdout.isatty()):
        print("Error: --tui requires an interactive terminal.", file=sys.stderr)
        return 1
    try:
        load_dotenv(find_dotenv(usecwd=True))
        history = fetch_contribution_history(args.username, days=args.days, all_time=args.all_time)
        if args.tui:

            def fetcher(username: str, *, days: int | None, all_time: bool):
                target = username
                if args.username is None and username.casefold() == history.login.casefold():
                    target = None
                return fetch_contribution_history(target, days=days, all_time=all_time)

            return run_tui(history, fetcher=fetcher, all_time=args.all_time, days=args.days)

        if args.plain or (not args.json and not sys.stdout.isatty()):
            stats = calculate_streaks(
                history.counts,
                today=history.today,
                window_start=history.window_start,
                history_complete=history.history_complete,
            )
            print(format_text(history.login, stats))
            return 0

        insights = calculate_insights(
            history.counts,
            today=history.today,
            window_start=history.window_start,
            history_complete=history.history_complete,
            mix=history.mix,
            now=datetime.now().astimezone(),
        )
    except (GitHubError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(format_json(history.login, insights.stats, insights))
    else:
        term_width = shutil.get_terminal_size((76, 24)).columns
        if term_width < 64:
            print(format_text(history.login, insights.stats))
        else:
            print(
                format_coach(
                    history.login,
                    insights,
                    color=not bool(os.environ.get("NO_COLOR")),
                    width=term_width,
                )
            )
    return 0
