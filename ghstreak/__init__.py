"""GitHub contribution streak analysis."""

from importlib.metadata import PackageNotFoundError, version

from .coach import format_coach
from .github import (
    APIError,
    AuthError,
    ContributionHistory,
    GitHubError,
    MissingTokenError,
    PermissionDeniedError,
    RateLimitError,
    UserNotFoundError,
    WindowResult,
    fetch_contribution_history,
    fetch_window,
    resolve_token,
)
from .streak import (
    ContributionMix,
    Streak,
    StreakInsights,
    StreakStats,
    WeekdayStats,
    analyze_streaks,
    calculate_insights,
    calculate_streaks,
    get_contributions,
    normalize_days,
)

try:
    __version__ = version("github-streak")
except PackageNotFoundError:
    __version__ = "0.2.1"

__all__ = [
    "APIError",
    "AuthError",
    "ContributionHistory",
    "ContributionMix",
    "GitHubError",
    "MissingTokenError",
    "PermissionDeniedError",
    "RateLimitError",
    "Streak",
    "StreakInsights",
    "StreakStats",
    "UserNotFoundError",
    "WeekdayStats",
    "WindowResult",
    "__version__",
    "analyze_streaks",
    "calculate_insights",
    "calculate_streaks",
    "fetch_contribution_history",
    "fetch_window",
    "format_coach",
    "get_contributions",
    "normalize_days",
    "resolve_token",
]
