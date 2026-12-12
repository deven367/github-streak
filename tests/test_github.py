import json
import subprocess
from datetime import date, timedelta
from unittest.mock import Mock

import pytest
import requests

from ghstreak import (
    APIError,
    AuthError,
    ContributionMix,
    GitHubError,
    MissingTokenError,
    PermissionDeniedError,
    RateLimitError,
    UserNotFoundError,
    WindowResult,
    __version__,
)
from ghstreak.github import (
    fetch_contribution_history,
    fetch_window,
    resolve_token,
    validate_token,
    validate_username,
)

TOKEN = "ghp_test_secret"
TODAY = date(2026, 12, 11)
DAY = timedelta(days=1)
FIRST_START = date(2025, 12, 12)
MIX_FIELDS = (
    "totalCommitContributions",
    "totalPullRequestContributions",
    "totalPullRequestReviewContributions",
    "totalIssueContributions",
)


@pytest.fixture
def session():
    return Mock(spec=requests.Session)


def response(payload=None, *, status=200, headers=None, raw=None):
    result = requests.Response()
    result.status_code = status
    result.headers.update(headers or {})
    result._content = json.dumps(payload).encode() if raw is None else raw
    return result


def calendar(rows=(), *, subject="user", past=False, years=(2026, 2025)):
    return {
        "data": {
            subject: {
                "login": "Octocat",
                "contributionsCollection": {
                    "hasActivityInThePast": past,
                    "contributionYears": list(years),
                    "contributionCalendar": {
                        "weeks": [
                            {
                                "contributionDays": [
                                    {
                                        "date": day.isoformat() if isinstance(day, date) else day,
                                        "contributionCount": count,
                                    }
                                    for day, count in rows
                                ]
                            }
                        ]
                    },
                },
            }
        }
    }


def window(session, username="octocat", token=TOKEN, **kwargs):
    options = {"start": FIRST_START, "end": TODAY, "timeout": 2.5, **kwargs}
    return fetch_window(username, token=token, session=session, **options)


def requested_windows(session):
    return [
        (call.kwargs["json"]["variables"]["from"], call.kwargs["json"]["variables"]["to"])
        for call in session.post.call_args_list
    ]


@pytest.mark.parametrize(("username", "subject"), [("octocat", "user"), (None, "viewer")])
def test_mix_is_requested_in_the_same_call_as_the_calendar(session, username, subject):
    payload = calendar([(TODAY, 16)], subject=subject)
    payload["data"][subject]["contributionsCollection"].update(zip(MIX_FIELDS, (10, 3, 2, 1)))
    session.post.return_value = response(payload)
    assert window(session, username=username).mix == ContributionMix(10, 3, 2, 1)
    session.post.assert_called_once()
    assert all(name in session.post.call_args.kwargs["json"]["query"] for name in MIX_FIELDS)


def test_mix_defaults_when_absent_in_legacy_response(session):
    session.post.return_value = response(calendar())
    assert window(session).mix == ContributionMix()


@pytest.mark.parametrize("field", MIX_FIELDS)
@pytest.mark.parametrize("value", [True, -1, None, 1.5, "2"])
def test_present_mix_fields_are_validated(session, field, value):
    payload = calendar()
    payload["data"]["user"]["contributionsCollection"][field] = value
    session.post.return_value = response(payload)
    with pytest.raises(APIError, match="non-negative integer"):
        window(session)


def test_mix_totals_across_nonoverlapping_windows(session):
    first = calendar([(TODAY, 4)], past=True)
    last = calendar([(FIRST_START - DAY, 5)])
    first["data"]["user"]["contributionsCollection"].update(zip(MIX_FIELDS, (3, 1, 0, 0)))
    last["data"]["user"]["contributionsCollection"].update(zip(MIX_FIELDS, (2, 0, 1, 2)))
    session.post.side_effect = [response(first), response(last)]
    history = fetch_contribution_history(
        "octocat", token=TOKEN, today=TODAY, all_time=True, session=session
    )
    assert history.mix == ContributionMix(5, 1, 1, 2)
    assert history.mix.total == 9
    assert requested_windows(session) == [
        ("2025-12-12T00:00:00Z", "2026-12-11T23:59:59Z"),
        ("2024-12-12T00:00:00Z", "2025-12-11T23:59:59Z"),
    ]


@pytest.mark.parametrize("username", ["a", "hub-BOT", "x" * 39, "0", "mona_acme", "hub-bot_corp1"])
def test_valid_username_is_preserved(username):
    assert validate_username(username) == username


@pytest.mark.parametrize(
    "username",
    [
        'octo"cat',
        "octo\ncat",
        "octocat\n",
        "",
        " ",
        "octo cat",
        "-octo",
        "octo-",
        "octo--cat",
        "_octo",
        "octo_",
        "octo__cat",
        "octo_cat_dog",
        "é",
        "x" * 40,
        123,
    ],
)
def test_invalid_login_is_rejected_before_http(session, username):
    with pytest.raises(ValueError, match="Invalid GitHub username"):
        window(session, username)
    session.post.assert_not_called()


@pytest.mark.parametrize(
    "token",
    [
        "",
        " ",
        "\t",
        "test token",
        "secret\nvalue",
        "secret\rvalue",
        "\x00value",
        "test\x7ftoken",
        "a\u00a0b",
        123,
        None,
    ],
)
def test_invalid_token_is_rejected_before_http_without_echoing_it(session, token):
    with pytest.raises(AuthError, match="Invalid GitHub token") as exc:
        window(session, token=token)
    if isinstance(token, str) and token.strip():
        assert token not in str(exc.value)
    session.post.assert_not_called()


def test_valid_token_is_preserved():
    assert validate_token(TOKEN) == TOKEN


def test_named_query_has_typed_variables_and_clips_and_deduplicates_days(session):
    session.post.return_value = response(
        calendar(
            [(FIRST_START - DAY, 3), (FIRST_START, 1), (TODAY, 0), (TODAY, 0), (TODAY + DAY, 5)],
            past=True,
        )
    )

    result = window(session)

    assert result == WindowResult(
        "Octocat", {FIRST_START: 1, TODAY: 0}, FIRST_START, TODAY, True, (2026, 2025)
    )
    args, kwargs = session.post.call_args
    assert args == ("https://api.github.com/graphql",)
    assert kwargs["headers"] == {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": f"github-streak/{__version__}",
    }
    assert kwargs["timeout"] == 2.5
    assert kwargs["allow_redirects"] is False
    query = kwargs["json"]["query"]
    assert "query($login: String!, $from: DateTime!, $to: DateTime!)" in query
    assert "user(login: $login)" in query
    assert "contributionsCollection(from: $from, to: $to)" in query
    assert "octocat" not in query
    assert kwargs["json"]["variables"] == {
        "login": "octocat",
        "from": "2025-12-12T00:00:00Z",
        "to": "2026-12-11T23:59:59Z",
    }


def test_viewer_query_omits_login_variable(session):
    session.post.return_value = response(calendar(subject="viewer"))

    assert window(session, None).login == "Octocat"
    body = session.post.call_args.kwargs["json"]
    assert "query($from: DateTime!, $to: DateTime!)" in body["query"]
    assert "viewer {" in body["query"]
    assert "$login" not in body["query"]
    assert "login" not in body["variables"]


def test_request_auth_prevents_netrc_and_session_credentials_replacing_bearer(
    tmp_path, monkeypatch
):
    netrc = tmp_path / "netrc"
    netrc.write_text("machine api.github.com login fallback password fallback\n")
    netrc.chmod(0o600)
    monkeypatch.setenv("NETRC", str(netrc))
    with requests.Session() as session:
        send = Mock(return_value=response(calendar()))
        monkeypatch.setattr(session, "send", send)
        assert (
            session.prepare_request(requests.Request("POST", "https://api.github.com/graphql"))
            .headers["Authorization"]
            .startswith("Basic ")
        )
        window(session)
        assert send.call_args.args[0].headers["Authorization"] == f"Bearer {TOKEN}"
        session.auth = ("session-user", "session-password")
        window(session)
        assert send.call_args.args[0].headers["Authorization"] == f"Bearer {TOKEN}"


def test_resolve_token_uses_env_in_order_and_preserves_malformed_values(monkeypatch):
    run = Mock()
    monkeypatch.setattr("ghstreak.github.subprocess.run", run)

    assert resolve_token({"GITHUB_TOKEN": "first", "GH_TOKEN": "second"}) == "first"
    assert resolve_token({"GITHUB_TOKEN": "", "GH_TOKEN": "second"}) == "second"
    assert resolve_token({"GITHUB_TOKEN": "   ", "GH_TOKEN": "second"}) == "   "
    assert resolve_token({}, allow_gh_cli=False) is None
    assert resolve_token({"GITHUB_TOKEN": "first"}, allow_gh_cli=False) == "first"
    run.assert_not_called()


def test_resolve_token_falls_back_to_gh_cli(monkeypatch):
    run = Mock(return_value=subprocess.CompletedProcess([], 0, "\tcli-token\n", ""))
    monkeypatch.setattr("ghstreak.github.subprocess.run", run)

    assert resolve_token({}) == "cli-token"
    run.assert_called_once_with(
        ["gh", "auth", "token"], capture_output=True, text=True, timeout=3, check=False
    )


@pytest.mark.parametrize(
    "failure",
    [
        FileNotFoundError(),
        subprocess.TimeoutExpired(["gh"], 3),
        subprocess.SubprocessError(),
        subprocess.CompletedProcess([], 1, "unexpected-token", ""),
        subprocess.CompletedProcess([], 0, "  \n", ""),
    ],
)
def test_resolve_token_ignores_gh_cli_failures(monkeypatch, failure):
    run = Mock()
    if isinstance(failure, Exception):
        run.side_effect = failure
    else:
        run.return_value = failure
    monkeypatch.setattr("ghstreak.github.subprocess.run", run)

    assert resolve_token({}) is None


def test_history_requires_token_with_actionable_error_when_gh_is_disabled(session, monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    run = Mock()
    monkeypatch.setattr("ghstreak.github.subprocess.run", run)

    with pytest.raises(MissingTokenError, match=r"GITHUB_TOKEN.*GH_TOKEN.*gh auth login"):
        fetch_contribution_history(today=TODAY, session=session, allow_gh_cli=False)
    run.assert_not_called()
    session.post.assert_not_called()


def test_history_resolves_environment_and_explicit_token_bypasses_lookup(session, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "   ")
    monkeypatch.setenv("GH_TOKEN", "fallback")
    with pytest.raises(AuthError):
        fetch_contribution_history("octocat", today=TODAY, session=session)
    session.post.assert_not_called()

    session.post.return_value = response(calendar())
    assert fetch_contribution_history(
        "octocat", token=TOKEN, today=TODAY, session=session
    ).login == ("Octocat")


@pytest.mark.parametrize("start", [TODAY + DAY, TODAY - 365 * DAY])
def test_window_rejects_reversed_or_oversize_windows(session, start):
    with pytest.raises(ValueError, match="365 calendar days"):
        window(session, start=start)
    session.post.assert_not_called()


@pytest.mark.parametrize(
    ("today", "start"),
    [
        (TODAY, FIRST_START),
        (date(2024, 2, 29), date(2023, 3, 2)),
        (date(2024, 3, 1), date(2023, 3, 3)),
    ],
)
def test_first_window_is_365_inclusive_days_across_leap_dates(session, today, start):
    session.post.return_value = response(calendar(subject="viewer"))
    history = fetch_contribution_history(token=TOKEN, today=today, session=session)

    assert requested_windows(session) == [(f"{start}T00:00:00Z", f"{today}T23:59:59Z")]
    assert history.today == history.window_end == today
    assert history.window_start == start
    assert history.history_complete


def test_history_snapshots_clock_once_while_paging(session, monkeypatch):
    clock = Mock(side_effect=[TODAY, TODAY + DAY])

    class Calendar(date):
        @classmethod
        def today(cls):
            return clock()

    monkeypatch.setattr("ghstreak.github.date", Calendar)
    session.post.side_effect = [response(calendar(past=True)), response(calendar())]

    history = fetch_contribution_history("octocat", token=TOKEN, all_time=True, session=session)

    clock.assert_called_once_with()
    assert history.today == history.window_end == TODAY
    assert session.post.call_count == 2
    assert history.history_complete


@pytest.mark.parametrize("days", [0, -1, True, False, 1.5, "365", 10**9])
def test_invalid_days_rejected_before_http(session, days):
    with pytest.raises(ValueError, match="days"):
        fetch_contribution_history("octocat", token=TOKEN, today=TODAY, days=days, session=session)
    session.post.assert_not_called()


@pytest.mark.parametrize("max_years", [0, -1, False, 1.5, "10"])
def test_invalid_max_years_rejected_before_http(session, max_years):
    with pytest.raises(ValueError, match="max_years"):
        fetch_contribution_history(token=TOKEN, max_years=max_years, today=TODAY, session=session)
    session.post.assert_not_called()


@pytest.mark.parametrize("days", [1, 365, 400])
def test_explicit_days_covers_exact_range_with_disjoint_windows(session, days):
    session.post.return_value = response(calendar(past=True))
    history = fetch_contribution_history(
        "octocat", token=TOKEN, today=TODAY, days=days, max_years=1, session=session
    )
    start = TODAY - (days - 1) * DAY
    expected = [(f"{max(start, FIRST_START)}T00:00:00Z", "2026-12-11T23:59:59Z")]
    if days > 365:
        expected.append((f"{start}T00:00:00Z", "2025-12-11T23:59:59Z"))

    assert requested_windows(session) == expected
    assert history.window_start == start
    assert not history.history_complete


def test_explicit_days_stops_when_no_earlier_activity_is_reported(session):
    session.post.return_value = response(calendar([(TODAY, 1)]))
    history = fetch_contribution_history(
        "octocat", token=TOKEN, today=TODAY, days=400, session=session
    )

    session.post.assert_called_once()
    assert history.counts == {TODAY: 1}
    assert history.window_start == FIRST_START
    assert history.history_complete


@pytest.mark.parametrize("mode", ["current", "at-risk", "previous"])
def test_lazy_paging_extends_streak_at_boundary(session, mode):
    if mode == "previous":
        rows = [(TODAY, 2), (FIRST_START, 1)]
    else:
        stop = 365 if mode == "current" else 364
        rows = [(FIRST_START + index * DAY, 1) for index in range(stop)]
    session.post.side_effect = [
        response(calendar(rows, past=True)),
        response(calendar([(FIRST_START - DAY, 4)])),
    ]

    history = fetch_contribution_history("octocat", token=TOKEN, today=TODAY, session=session)

    assert requested_windows(session) == [
        ("2025-12-12T00:00:00Z", "2026-12-11T23:59:59Z"),
        ("2024-12-12T00:00:00Z", "2025-12-11T23:59:59Z"),
    ]
    assert history.history_complete
    assert history.window_start == date(2024, 12, 12)
    assert history.counts == {**dict(rows), FIRST_START - DAY: 4}


@pytest.mark.parametrize("rows", [[], [(FIRST_START, 0)], [(TODAY, 1), (TODAY - 2 * DAY, 3)]])
def test_lazy_history_does_not_page_when_current_and_previous_are_bounded(session, rows):
    session.post.return_value = response(calendar(rows, past=True))
    history = fetch_contribution_history("octocat", token=TOKEN, today=TODAY, session=session)

    session.post.assert_called_once()
    assert history.counts == dict(rows)
    assert not history.history_complete


@pytest.mark.parametrize("all_time", [True, False])
def test_paging_respects_requested_cap(session, all_time):
    session.post.return_value = response(calendar([(FIRST_START, 1)], past=True))
    history = fetch_contribution_history(
        "octocat", token=TOKEN, today=TODAY, all_time=all_time, max_years=1, session=session
    )

    session.post.assert_called_once()
    assert not history.history_complete


def test_all_time_pages_through_empty_windows_until_completion(session):
    session.post.side_effect = [
        response(calendar([(TODAY, 1)], past=True, years=(2026, 2024))),
        response(calendar(past=True, years=(2026, 2024))),
        response(calendar([(date(2024, 12, 10), 1)])),
    ]

    history = fetch_contribution_history(
        "octocat", token=TOKEN, today=TODAY, all_time=True, session=session
    )

    assert session.post.call_count == 3
    assert history.counts == {TODAY: 1, date(2024, 12, 10): 1}
    assert history.history_complete


@pytest.mark.parametrize(("all_time", "cap"), [(False, 10), (True, 30)])
def test_default_history_caps(monkeypatch, all_time, cap):
    def full_window(username, *, start, end, **kwargs):
        counts = {start + offset * DAY: 1 for offset in range((end - start).days + 1)}
        return WindowResult("Octocat", counts, start, end, True, (2026, 1990))

    fetch = Mock(side_effect=full_window)
    monkeypatch.setattr("ghstreak.github.fetch_window", fetch)

    history = fetch_contribution_history("octocat", token=TOKEN, today=TODAY, all_time=all_time)

    assert fetch.call_count == cap
    assert not history.history_complete


def test_overlapping_window_data_conflicts_are_rejected(monkeypatch):
    fetch = Mock(
        side_effect=[
            WindowResult("Octocat", {FIRST_START: 1}, FIRST_START, TODAY, True, (2025,)),
            WindowResult(
                "Octocat",
                {FIRST_START: 2},
                FIRST_START - 365 * DAY,
                FIRST_START - DAY,
                False,
                (2025,),
            ),
        ]
    )
    monkeypatch.setattr("ghstreak.github.fetch_window", fetch)

    with pytest.raises(APIError, match="Conflicting contribution counts"):
        fetch_contribution_history("octocat", token=TOKEN, today=TODAY, all_time=True)


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (401, AuthError),
        (403, PermissionDeniedError),
        (500, APIError),
        (503, APIError),
        (302, APIError),
    ],
)
def test_http_errors_are_typed_and_never_echo_response_or_credentials(session, status, error):
    session.post.return_value = response(status=status, raw=TOKEN.encode())

    with pytest.raises(error) as exc:
        window(session)
    assert isinstance(exc.value, GitHubError)
    assert TOKEN not in str(exc.value)


@pytest.mark.parametrize(
    ("status", "headers", "payload"),
    [
        (429, {}, None),
        (403, {"x-ratelimit-remaining": "0"}, None),
        (403, {"retry-after": "17"}, None),
        (403, {}, {"message": "You exceeded a secondary rate limit."}),
        (403, {}, {"errors": [{"type": "RATE_LIMITED"}]}),
        (200, {}, {"errors": [{"type": "RATE_LIMITED"}]}),
        (200, {}, {"errors": [{"message": "API rate limit exceeded."}]}),
    ],
)
def test_rate_limits_classified_by_status_headers_and_message(session, status, headers, payload):
    session.post.return_value = response(payload, status=status, headers=headers)

    with pytest.raises(RateLimitError, match="rate limit") as exc:
        window(session)

    assert exc.value.retry_after == (17 if "retry-after" in headers else None)
    assert exc.value.reset_at is None
    session.post.assert_called_once()


@pytest.mark.parametrize(
    ("headers", "retry_after", "reset_at"),
    [
        ({"Retry-After": "17", "X-RateLimit-Reset": "1"}, 17, "1970-01-01T00:00:01+00:00"),
        ({"Retry-After": "bad", "X-RateLimit-Reset": str(10**40)}, None, None),
        ({"Retry-After": "-1", "X-RateLimit-Reset": "-1"}, None, None),
    ],
)
def test_rate_limit_headers_are_parsed_or_ignored_when_invalid(
    session, headers, retry_after, reset_at
):
    session.post.return_value = response(status=429, headers=headers)

    with pytest.raises(RateLimitError) as exc:
        window(session)
    assert exc.value.retry_after == retry_after
    assert exc.value.reset_at == reset_at


@pytest.mark.parametrize(
    ("payload", "username", "error"),
    [
        ({"errors": [{"type": "NOT_FOUND"}]}, "octocat", UserNotFoundError),
        ({"data": {"user": None}}, "octocat", UserNotFoundError),
        ({"errors": [{"type": "NOT_FOUND"}]}, None, APIError),
        ({"data": {"viewer": None}}, None, APIError),
        ({"errors": [{"type": "FORBIDDEN"}]}, "octocat", PermissionDeniedError),
        ({"errors": [{"type": "INSUFFICIENT_SCOPES"}]}, None, PermissionDeniedError),
    ],
)
def test_graphql_errors_are_typed(session, payload, username, error):
    session.post.return_value = response(payload)

    with pytest.raises(error):
        window(session, username)


def test_partial_graphql_errors_are_joined_concisely_with_a_redacted_token(session):
    payload = calendar([(TODAY, 1)])
    payload["errors"] = [{"message": "Invalid\nfield."}, {"message": f"Bad request {TOKEN}."}]
    session.post.return_value = response(payload)

    with pytest.raises(APIError) as exc:
        window(session)

    message = str(exc.value)
    assert "Invalid field." in message and "Bad request [redacted]." in message
    assert "\n" not in message
    assert TOKEN not in message


@pytest.mark.parametrize("raw", [b"<html>upstream error", b'{"data": ', b"null", b"[]", b'"ok"'])
def test_malformed_or_non_object_json_is_an_api_error(session, raw):
    session.post.return_value = response(raw=raw)

    with pytest.raises(APIError, match="JSON"):
        window(session)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("data",), []),
        (("data", "user"), []),
        (("data", "user", "login"), ""),
        (("data", "user", "contributionsCollection"), None),
        (("hasActivityInThePast",), 0),
        (("contributionYears",), [True]),
        (("contributionYears",), "2026"),
        (("contributionCalendar",), None),
        (("contributionCalendar", "weeks"), {}),
        (("contributionCalendar", "weeks", 0), None),
        (("contributionCalendar", "weeks", 0, "contributionDays"), {}),
        (("contributionCalendar", "weeks", 0, "contributionDays", 0), "2026-12-11"),
    ],
)
def test_bad_graphql_schema_is_an_api_error(session, path, value):
    payload = calendar([(TODAY, 1)])
    parent = payload if path[0] == "data" else payload["data"]["user"]["contributionsCollection"]
    for key in path[:-1]:
        parent = parent[key]
    parent[path[-1]] = value
    session.post.return_value = response(payload)

    with pytest.raises(APIError, match="Invalid GitHub response"):
        window(session)


@pytest.mark.parametrize(
    "rows",
    [
        [(TODAY, 1), (TODAY, 2)],
        [("20261211", 1)],
        [("2026-02-29", 1)],
        [(42, 1)],
        [(TODAY, False)],
        [(TODAY, True)],
        [(TODAY, -1)],
        [(TODAY, "1")],
        [(TODAY, 1.5)],
    ],
)
def test_invalid_calendar_rows_are_rejected(session, rows):
    session.post.return_value = response(calendar(rows))

    with pytest.raises(APIError, match="Invalid GitHub response"):
        window(session)


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (requests.Timeout, "timed out"),
        (requests.ConnectionError, "connect"),
        (requests.RequestException, "request failed"),
    ],
)
def test_transport_failures_are_typed_and_do_not_echo_credentials(session, error, message):
    session.post.side_effect = error(TOKEN)

    with pytest.raises(APIError, match=message) as exc:
        window(session)
    assert TOKEN not in str(exc.value)
    session.post.assert_called_once()
