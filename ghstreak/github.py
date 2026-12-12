"""GitHub GraphQL client and contribution history paging."""

from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

import requests

from .streak import ContributionMix, calculate_streaks, normalize_days

_GRAPHQL_URL = "https://api.github.com/graphql"
_USERNAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}(?:_[A-Za-z0-9]+)?")
_WINDOW_DAYS = 365
_MAX_DAYS = 36_500
_DAY = timedelta(days=1)

_USER_QUERY = """
query($login: String!, $from: DateTime!, $to: DateTime!) {
  user(login: $login) {
    login
    contributionsCollection(from: $from, to: $to) {
      hasActivityInThePast
      contributionYears
      totalCommitContributions
      totalPullRequestContributions
      totalPullRequestReviewContributions
      totalIssueContributions
      contributionCalendar { weeks { contributionDays { date contributionCount } } }
    }
  }
}
"""

_VIEWER_QUERY = """
query($from: DateTime!, $to: DateTime!) {
  viewer {
    login
    contributionsCollection(from: $from, to: $to) {
      hasActivityInThePast
      contributionYears
      totalCommitContributions
      totalPullRequestContributions
      totalPullRequestReviewContributions
      totalIssueContributions
      contributionCalendar { weeks { contributionDays { date contributionCount } } }
    }
  }
}
"""


class GitHubError(Exception):
    """Base class for contribution client errors."""


class MissingTokenError(GitHubError):
    """No GitHub credentials were available."""


class AuthError(GitHubError):
    """The token was invalid or GitHub rejected it."""


class PermissionDeniedError(GitHubError):
    """The token lacks permission to read the requested data."""


class RateLimitError(GitHubError):
    """GitHub refused the request because a rate limit was reached."""

    def __init__(
        self,
        message: str = "GitHub API rate limit exceeded.",
        *,
        reset_at: str | None = None,
        retry_after: int | None = None,
    ) -> None:
        super().__init__(message)
        self.reset_at = reset_at
        self.retry_after = retry_after


class UserNotFoundError(GitHubError):
    """The requested GitHub user does not exist or is inaccessible."""


class APIError(GitHubError):
    """A transport, HTTP, or GraphQL response error."""


class _BearerAuth(requests.auth.AuthBase):
    def __init__(self, token: str) -> None:
        self._token = token

    def __call__(self, request: requests.PreparedRequest) -> requests.PreparedRequest:
        request.headers["Authorization"] = f"Bearer {self._token}"
        return request


def validate_username(username: str) -> str:
    if not isinstance(username, str) or not _USERNAME.fullmatch(username):
        raise ValueError(
            "Invalid GitHub username. Use letters, digits, single hyphens, or an EMU _shortcode suffix."
        )
    return username


def validate_token(token: str) -> str:
    if (
        not isinstance(token, str)
        or not token
        or not token.isascii()
        or not token.isprintable()
        or " " in token
    ):
        raise AuthError(
            "Invalid GitHub token. Use a token without whitespace or control characters."
        )
    return token


def resolve_token(env: Mapping[str, str] | None = None, *, allow_gh_cli: bool = True) -> str | None:
    """Read credentials from the environment, then optionally from GitHub CLI."""
    source = os.environ if env is None else env
    for key in ("GITHUB_TOKEN", "GH_TOKEN"):
        raw = source.get(key)
        if raw:
            return raw

    if not allow_gh_cli:
        return None
    try:
        result = subprocess.run(
            ["gh", "auth", "token"], capture_output=True, text=True, timeout=3, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


@dataclass(frozen=True)
class WindowResult:
    login: str
    counts: dict[date, int]
    start: date
    end: date
    has_activity_in_past: bool
    contribution_years: tuple[int, ...]
    mix: ContributionMix = field(default_factory=ContributionMix)


@dataclass(frozen=True)
class ContributionHistory:
    login: str
    counts: dict[date, int]
    today: date
    window_start: date
    window_end: date
    history_complete: bool
    mix: ContributionMix = field(default_factory=ContributionMix)


def _nonnegative_int(raw: str | None) -> int | None:
    try:
        value = int(raw) if raw is not None else None
    except ValueError:
        return None
    return value if value is not None and value >= 0 else None


def _rate_limit_error(response: requests.Response) -> RateLimitError:
    retry_after = _nonnegative_int(response.headers.get("Retry-After"))
    reset_epoch = _nonnegative_int(response.headers.get("X-RateLimit-Reset"))
    reset_at = None
    if reset_epoch is not None:
        try:
            reset_at = datetime.fromtimestamp(reset_epoch, tz=timezone.utc).isoformat()
        except (OverflowError, OSError, ValueError):
            pass

    message = "GitHub API rate limit exceeded."
    if retry_after is not None:
        message += f" Retry after {retry_after} seconds."
    elif reset_at is not None:
        message += f" Rate limit resets at {reset_at}."
    return RateLimitError(message, reset_at=reset_at, retry_after=retry_after)


def _json_object(response: requests.Response) -> dict:
    try:
        payload = response.json()
    except ValueError:
        raise APIError("GitHub returned invalid JSON.") from None
    if not isinstance(payload, dict):
        raise APIError("GitHub returned a non-object JSON response.")
    return payload


def _graphql_errors(errors: object) -> tuple[set[str], list[str]]:
    if not isinstance(errors, list):
        raise APIError("GitHub returned an invalid GraphQL errors field.")
    types = set()
    messages = []
    for error in errors:
        if not isinstance(error, dict):
            raise APIError("GitHub returned an invalid GraphQL error.")
        kind = error.get("type")
        if isinstance(kind, str):
            types.add(kind.upper())
        message = error.get("message")
        if isinstance(message, str):
            messages.append(message)
    return types, messages


def _is_rate_limit(message: str) -> bool:
    return bool(re.search(r"\brate[\s_-]+limit", message, re.IGNORECASE))


def _forbidden(response: requests.Response) -> GitHubError:
    if response.headers.get("X-RateLimit-Remaining") == "0" or "Retry-After" in response.headers:
        return _rate_limit_error(response)
    try:
        payload = _json_object(response)
        message = payload.get("message")
        if isinstance(message, str) and _is_rate_limit(message):
            return _rate_limit_error(response)
        types, messages = _graphql_errors(payload.get("errors", []))
        if "RATE_LIMITED" in types or any(map(_is_rate_limit, messages)):
            return _rate_limit_error(response)
    except APIError:
        pass
    return PermissionDeniedError("GitHub denied access. Check your token permissions.")


def _object_field(parent: dict, name: str) -> dict:
    value = parent.get(name)
    if not isinstance(value, dict):
        raise APIError(f"Invalid GitHub response: expected an object for {name}.")
    return value


def _list_field(parent: dict, name: str) -> list:
    value = parent.get(name)
    if not isinstance(value, list):
        raise APIError(f"Invalid GitHub response: expected a list for {name}.")
    return value


def _calendar_counts(collection: dict) -> dict[date, int]:
    calendar = _object_field(collection, "contributionCalendar")
    rows = []
    for week in _list_field(calendar, "weeks"):
        if not isinstance(week, dict):
            raise APIError("Invalid GitHub response: expected a calendar week object.")
        for day in _list_field(week, "contributionDays"):
            if not isinstance(day, dict) or not isinstance(day.get("date"), str):
                raise APIError("Invalid GitHub response: expected a dated contribution day.")
            rows.append((day["date"], day.get("contributionCount")))
    try:
        return normalize_days(rows)
    except ValueError as exc:
        raise APIError(f"Invalid GitHub response: {exc}") from None


def fetch_window(
    username: str | None,
    *,
    token: str,
    start: date,
    end: date,
    timeout: float | tuple[float, float] = (5.0, 15.0),
    session: requests.Session | None = None,
) -> WindowResult:
    """Fetch one inclusive window of at most 365 calendar days."""
    from . import __version__

    validate_token(token)
    if username is not None:
        validate_username(username)
    if start > end or (end - start).days >= _WINDOW_DAYS:
        raise ValueError("A contribution window must span 1 to 365 calendar days.")

    variables = {"from": f"{start.isoformat()}T00:00:00Z", "to": f"{end.isoformat()}T23:59:59Z"}
    query, target = _VIEWER_QUERY, "viewer"
    if username is not None:
        query, target = _USER_QUERY, "user"
        variables["login"] = username

    client = requests if session is None else session
    try:
        response = client.post(
            _GRAPHQL_URL,
            auth=_BearerAuth(token),
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": f"github-streak/{__version__}",
            },
            json={"query": query, "variables": variables},
            timeout=timeout,
            allow_redirects=False,
        )
    except requests.Timeout:
        raise APIError("GitHub API request timed out.") from None
    except requests.ConnectionError:
        raise APIError("Could not connect to the GitHub API.") from None
    except requests.RequestException:
        raise APIError("GitHub API request failed.") from None

    if response.status_code == 401:
        raise AuthError("GitHub rejected the token. Check that it is valid and has not expired.")
    if response.status_code == 429:
        raise _rate_limit_error(response)
    if response.status_code == 403:
        raise _forbidden(response)
    if response.status_code != 200:
        raise APIError(f"GitHub API returned HTTP {response.status_code}.")

    payload = _json_object(response)
    if "errors" in payload:
        types, messages = _graphql_errors(payload["errors"])
        if "RATE_LIMITED" in types or any(map(_is_rate_limit, messages)):
            raise _rate_limit_error(response)
        if username is not None and "NOT_FOUND" in types:
            raise UserNotFoundError("GitHub user not found.")
        if types & {"FORBIDDEN", "INSUFFICIENT_SCOPES"}:
            raise PermissionDeniedError("GitHub denied access. Check your token permissions.")
        if payload["errors"]:
            detail = " ".join(
                " ".join(message.replace(token, "[redacted]").split()) for message in messages
            ).strip()
            summary = f"GitHub GraphQL error: {detail[:300]}" if detail else "GitHub GraphQL error."
            raise APIError(summary)

    data = _object_field(payload, "data")
    if target == "user" and "user" in data and data["user"] is None:
        raise UserNotFoundError("GitHub user not found.")
    account = _object_field(data, target)
    login = account.get("login")
    if not isinstance(login, str) or not _USERNAME.fullmatch(login):
        raise APIError("Invalid GitHub response: expected a valid login.")
    collection = _object_field(account, "contributionsCollection")
    has_past = collection.get("hasActivityInThePast")
    if not isinstance(has_past, bool):
        raise APIError("Invalid GitHub response: expected a boolean for hasActivityInThePast.")
    years = _list_field(collection, "contributionYears")
    if any(isinstance(year, bool) or not isinstance(year, int) for year in years):
        raise APIError("Invalid GitHub response: expected integer contribution years.")
    counts = {
        day: count for day, count in _calendar_counts(collection).items() if start <= day <= end
    }
    try:
        mix = ContributionMix(
            commits=collection.get("totalCommitContributions", 0),
            pull_requests=collection.get("totalPullRequestContributions", 0),
            reviews=collection.get("totalPullRequestReviewContributions", 0),
            issues=collection.get("totalIssueContributions", 0),
        )
    except ValueError as exc:
        raise APIError(f"Invalid GitHub response: {exc}") from None
    return WindowResult(login, counts, start, end, has_past, tuple(years), mix)


def fetch_contribution_history(
    username: str | None = None,
    *,
    token: str | None = None,
    today: date | None = None,
    days: int | None = None,
    all_time: bool = False,
    max_years: int | None = None,
    timeout: float | tuple[float, float] = (5.0, 15.0),
    session: requests.Session | None = None,
    allow_gh_cli: bool = True,
) -> ContributionHistory:
    """Fetch a fixed number of days, all history, or just enough to bound recent streaks."""
    ref_today = today if today is not None else date.today()
    if days is not None and (
        isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= _MAX_DAYS
    ):
        raise ValueError(f"days must be an integer between 1 and {_MAX_DAYS}.")
    if max_years is None:
        max_years = 30 if all_time else 10
    if isinstance(max_years, bool) or not isinstance(max_years, int) or max_years < 1:
        raise ValueError("max_years must be a positive integer.")

    if username is not None:
        validate_username(username)
    if token is None:
        token = resolve_token(allow_gh_cli=allow_gh_cli)
    if token is None:
        raise MissingTokenError("Set GITHUB_TOKEN or GH_TOKEN, or run 'gh auth login'.")

    floor = date.min
    if days is not None:
        floor = date.fromordinal(max(floor.toordinal(), ref_today.toordinal() - days + 1))
    counts: dict[date, int] = {}
    mix = ContributionMix()
    end = ref_today
    windows_fetched = 0
    while True:
        start = end - timedelta(days=min(_WINDOW_DAYS - 1, (end - floor).days))
        window = fetch_window(
            username, token=token, start=start, end=end, timeout=timeout, session=session
        )
        for day, count in window.counts.items():
            if counts.setdefault(day, count) != count:
                raise APIError(f"Conflicting contribution counts for {day.isoformat()}.")
        mix += window.mix
        windows_fetched += 1

        if not window.has_activity_in_past or start == floor:
            break
        if days is None:
            if windows_fetched >= max_years:
                break
            if not all_time:
                stats = calculate_streaks(
                    counts, today=ref_today, window_start=start, history_complete=False
                )
                if not (stats.current_truncated or stats.previous_truncated):
                    break
        end = start - _DAY

    return ContributionHistory(
        window.login, counts, ref_today, start, ref_today, not window.has_activity_in_past, mix
    )
