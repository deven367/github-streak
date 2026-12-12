# ghstreak

[![Tests](https://github.com/deven367/github-streak/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/deven367/github-streak/actions/workflows/tests.yml)
[![Release](https://img.shields.io/github/v/release/deven367/github-streak)](https://github.com/deven367/github-streak/releases/latest)

[ghstreak](https://stilltrying.io/github-streak/) tracks your current, previous, and longest
GitHub contribution streaks from the command line or Python.

## Installation

```bash
pip install github-streak
```

Requires Python 3.9 or later. Sign in with `gh auth login` or set `GITHUB_TOKEN`.

![Streak Studio Insights showing a 21-day streak, weekday patterns, and recent runs](https://raw.githubusercontent.com/deven367/github-streak/main/docs/assets/insights.png)

**Streak Studio** · Run `ghstreak --tui` to explore your streaks. Press `2` to see the calendar.

<details>
<summary>Calendar</summary>

![Contribution calendar with blue diamonds marking the selected 21-day streak](https://raw.githubusercontent.com/deven367/github-streak/main/docs/assets/calendar.png)

</details>

<details>
<summary>Inline coach</summary>

Run `ghstreak` for a quick summary in your terminal.

![Inline coach showing progress toward a 34-day record and contribution types](https://raw.githubusercontent.com/deven367/github-streak/main/docs/assets/coach.png)

</details>

_Screenshots use sample data._

## Authentication

GitHub's GraphQL API requires a token. Set `GITHUB_TOKEN` or `GH_TOKEN` in your environment,
add one to a local `.env` file for the CLI, or sign in with `gh auth login`. The CLI loads
`.env` from the current directory or its parents without overwriting existing environment
variables. Credential lookup checks `GITHUB_TOKEN`, then `GH_TOKEN`, then `gh auth token`.

Your token's access and the profile owner's private contribution settings determine which private
contributions GitHub includes. GitHub can show anonymized counts for private contributions.
[GitHub contribution visibility](https://docs.github.com/en/account-and-profile/concepts/contributions-on-your-profile#public-and-private-repository-activity)

## CLI

```bash
ghstreak                        # authenticated GitHub account
ghstreak octocat
ghstreak octocat --days 90      # 90 calendar days including today
ghstreak octocat --all-time
ghstreak --tui octocat         # interactive Streak Studio
ghstreak octocat --plain       # plain-text streak summary
ghstreak --json
ghstreak --version
```

`python -m ghstreak` accepts the same options. The default looks back 365 days and fetches older
windows if the current or previous streak reaches the start of the window, up to 10 windows.
`--all-time` fetches up to 30 windows and stops when GitHub reports no earlier activity.
`--days` and `--all-time` are mutually exclusive.

### Inline Streak Coach

In a terminal at least 64 columns wide, `ghstreak` prints a Rich dashboard showing current streak
status, time left until local midnight when at risk, and progress toward your personal best.
It compares your last 30 days with your daily average over the fetched window, counts how often
you contributed on each weekday and which weekdays ended the most streaks, and shows your
peak day, median streak, and average gap. The contribution mix shows the share of visible commits,
pull requests, reviews, and issues. GitHub returns those counts with the calendar in the same request.
Private and other contribution types can make the calendar total differ from the mix total.
[GitHub GraphQL contributions collection](https://docs.github.com/en/graphql/reference/users#contributionscollection)

Set `NO_COLOR=1` to disable color. Use `--plain` for the original streak summary, which is also
the default below 64 columns and when output is redirected or piped. `--json` gives you the
summary and an `insights` object for scripts. Use one of `--tui`, `--plain`, and `--json` at a time.

### Streak Studio

`ghstreak --tui [username]` opens a full-screen Textual dashboard. Click either tab or press
`1`, `2`, or `Tab` to switch views. At 90 columns and wider, Insights places the streak coach
beside the run table. In narrower terminals the table sits below the coach. Scroll down or
press `↓` to navigate the runs, and press `1` to return to the top.

| View | Controls |
| --- | --- |
| `[1] Insights` | Click a row or use `↑` / `↓` or `k` / `j` to select a streak, `s` to sort by recency or length, `Enter` to open the selected streak in Calendar |
| `[2] Calendar` | Click a day, use `←` / `→` or `h` / `l` to move a week, `↑` / `↓` or `k` / `j` to move a day, `[` / `]` or `p` / `n` to jump to an older or newer streak, `Enter` to select the cursor's streak in Insights |
| Both views | `u` to enter a username with `Enter` or cancel with `Esc`, `a` to toggle the history window, `r` to refresh, `q` to quit |

The calendar pans as you move. Blue diamonds mark the selected streak, and the inspector
shows the contribution count and streak position for the day under the cursor. The at-risk
countdown updates every minute. You can keep navigating while Studio fetches a new user, changes
the history window, or refreshes your data. Switching back from all-time restores the original window, including
`--days` if supplied.

A streak is a run of consecutive calendar days with at least one contribution. If you contributed
yesterday, your streak stays current and is marked at risk until you contribute today. If you also
missed yesterday, the most recent run becomes the previous streak. Ties for longest streak go to the
more recent run.

A `+` marks a current or previous streak that might extend beyond the fetched history. When the
history is incomplete, the longest streak is reported for the fetched date range. JSON output includes
the streak dates and lengths, truncation flags, history window, and contribution totals.

## Python API

```python
from ghstreak import calculate_insights, fetch_contribution_history

history = fetch_contribution_history("octocat")
insights = calculate_insights(
    history.counts,
    today=history.today,
    window_start=history.window_start,
    history_complete=history.history_complete,
    mix=history.mix,
)
stats = insights.stats
print(stats.current.length if stats.current else 0)
```

Use `normalize_days()` to convert your own date/count rows before calling `calculate_streaks()`.
`get_contributions(username, days=365)` and `analyze_streaks(rows)` remain available for callers
that use lists and dictionaries. The library reads credentials from the environment or GitHub CLI,
and accepts an explicit `token=` for fetches.

## Development

```bash
pip install -e '.[dev]'
pytest
ruff check ghstreak tests
```

The test suite uses mocked GitHub responses and GitHub CLI calls.
