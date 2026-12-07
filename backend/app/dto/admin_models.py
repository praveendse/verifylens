"""Admin overview response (Admin > Overview tab)."""
from pydantic import BaseModel

from app.dto.history_models import OutcomeBuckets, OutcomeCounts


class UserCounts(BaseModel):
    total: int
    admins: int
    inactive: int
    # Account mix for the overview bar: these three add up to total.
    active_admins: int
    active_users: int


class PeriodCounts(OutcomeCounts):
    active_users: int = 0  # distinct users who searched in the period


class DailyActivity(OutcomeBuckets):
    date: str  # UTC calendar day, YYYY-MM-DD


class UserBrief(BaseModel):
    id: int
    username: str
    full_name: str | None


class TopUser(UserBrief):
    searches: int


class IdleUsers(BaseModel):
    count: int
    sample: list[UserBrief]


class RecentError(BaseModel):
    id: int
    query: str
    code: str | None
    label: str
    created_at: str | None  # ISO 8601 with explicit UTC offset
    username: str | None    # None when the user was deleted


class ErrorCause(BaseModel):
    code: str
    label: str
    count: int


class GeminiCost(BaseModel):
    """Estimated Gemini cost in USD (standard paid tier prices, see gemini_pricing).

    Not the bill: free allowances, discounts and taxes are not visible here.
    """
    total_usd: float            # trend window; the three parts add up to it
    standard_usd: float
    super_usd: float            # Super mode: blind description + verification
    wasted_usd: float           # answers rejected by our checks (billed, then retried)
    requests: int
    failed: int                 # the request itself failed (not billed)
    unpriced: int               # requests for a model with no price (not in the total)
    searches: int               # searches that called Gemini
    avg_per_search_usd: float | None
    cache_hits: int             # searches answered from the verdict cache
    cache_saved_usd: float      # cache hits x average cost of a search in that mode
    month_to_date_usd: float    # current UTC calendar month
    month_projected_usd: float  # month-to-date daily rate x days in the month
    prices_as_of: str           # YYYY-MM-DD the price table was last checked
    # Set when recording started inside the window, so the numbers cover less
    # than trend_days. ISO 8601 with explicit UTC offset.
    tracked_since: str | None = None


class AdminOverviewResponse(BaseModel):
    generated_at: str
    trend_days: int
    kpi_days: int
    users: UserCounts
    last_period: PeriodCounts
    previous_period: PeriodCounts
    daily: list[DailyActivity]
    top_users: list[TopUser]
    idle_users: IdleUsers
    recent_errors: list[RecentError]
    error_causes: list[ErrorCause]
    gemini_cost: GeminiCost
