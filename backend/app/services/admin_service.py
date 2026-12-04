"""Business logic and response preparation for the admin overview. Days are UTC calendar days."""
from datetime import datetime, time, timedelta, timezone

from sqlmodel import Session

from app.dto.admin_models import (
    AdminOverviewResponse,
    DailyActivity,
    ErrorCause,
    GeminiCost,
    IdleUsers,
    PeriodCounts,
    RecentError,
    TopUser,
    UserBrief,
    UserCounts,
)
from app.infra.db.admin_repository import AdminRepository
from app.infra.db.models import User
from app.services.gemini_pricing import PRICES_AS_OF
from app.services.search_errors import describe

TREND_DAYS = 30        # activity chart, top users, idle accounts, error causes
KPI_DAYS = 7           # headline tiles, compared with the 7 days before
TOP_USERS = 5
IDLE_SAMPLE = 5
RECENT_ERRORS = 8
ERROR_CAUSES = 3


def _label(code: str) -> str:
    return describe(code).label


def _merge_causes(causes) -> list[ErrorCause]:
    """Old records store class names, new ones codes; both can share a label.
    Merge rows by label, then keep the most common few."""
    merged: dict[str, ErrorCause] = {}
    for code, n in causes:
        row = merged.setdefault(_label(code), ErrorCause(code=code, label=_label(code), count=0))
        row.count += n
    return sorted(merged.values(), key=lambda r: -r.count)[:ERROR_CAUSES]


def _window(repository: AdminRepository, start: datetime, end: datetime) -> PeriodCounts:
    counts = PeriodCounts()
    for bucket, n in repository.get_period_outcomes(start, end):
        setattr(counts, bucket, getattr(counts, bucket) + n)
        counts.total += n
    counts.active_users = repository.count_active_users(start, end)
    return counts


def _daily(repository: AdminRepository, start: datetime) -> list[DailyActivity]:
    """Zero-filled, so the chart has one bar per day."""
    dates = [(start + timedelta(days=i)).date().isoformat() for i in range(TREND_DAYS)]
    daily = {d: DailyActivity(date=d) for d in dates}
    for d, bucket, n in repository.get_daily_activity(start):
        key = str(d)[:10]
        if key in daily:
            setattr(daily[key], bucket, getattr(daily[key], bucket) + n)
    return list(daily.values())


def _iso_utc(value: datetime | None) -> str | None:
    """Stored datetimes are naive UTC; label them so browsers convert correctly."""
    if value is None:
        return None
    return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).isoformat()


def _user_brief(user: User) -> UserBrief:
    return UserBrief(id=user.id, username=user.username, full_name=user.full_name)


def _month_projection(repository: AdminRepository, now: datetime, first: datetime | None) -> tuple[float, float]:
    """(month to date, projected month total): the daily rate so far x days in the month.

    The rate counts from when recording started if that was this month, and
    from at least one day, so a single early search doesn't inflate it.
    """
    month_start = datetime.combine(now.date().replace(day=1), time.min, tzinfo=timezone.utc)
    next_month = (month_start + timedelta(days=32)).replace(day=1)
    to_date = repository.sum_gemini_cost(month_start)
    start = max(month_start, first) if first else month_start
    elapsed_days = max((now - start).total_seconds() / 86400, 1.0)
    return to_date, to_date / elapsed_days * (next_month - month_start).days


def _gemini_cost(repository: AdminRepository, since: datetime, now: datetime) -> GeminiCost:
    parts = {"standard": 0.0, "super": 0.0, "wasted": 0.0}
    requests = failed = unpriced = 0
    for part, cost, n, n_failed, n_unpriced in repository.get_gemini_cost(since):
        parts[part] += cost
        requests, failed, unpriced = requests + n, failed + n_failed, unpriced + n_unpriced

    # Average cost of one search per mode, to value the cache hits.
    per_search: dict[str, tuple[float, int]] = {}
    for mode, cost, n in repository.get_gemini_cost_per_search(since):
        old_cost, old_n = per_search.get(mode or "standard", (0.0, 0))
        per_search[mode or "standard"] = (old_cost + cost, old_n + n)
    searches = sum(n for _, n in per_search.values())
    linked_cost = sum(cost for cost, _ in per_search.values())
    hits = repository.get_cache_hits(since)
    saved = 0.0
    for mode, n in hits:
        cost, n_searches = per_search.get(mode or "standard", (0.0, 0))
        if n_searches:
            saved += n * cost / n_searches

    first = repository.first_gemini_call()
    if first is not None and first.tzinfo is None:
        first = first.replace(tzinfo=timezone.utc)
    to_date, projected = _month_projection(repository, now, first)
    return GeminiCost(
        total_usd=sum(parts.values()), standard_usd=parts["standard"],
        super_usd=parts["super"], wasted_usd=parts["wasted"],
        requests=requests, failed=failed, unpriced=unpriced,
        searches=searches, avg_per_search_usd=linked_cost / searches if searches else None,
        cache_hits=sum(n for _, n in hits), cache_saved_usd=saved,
        month_to_date_usd=to_date, month_projected_usd=projected,
        prices_as_of=PRICES_AS_OF,
        tracked_since=_iso_utc(first) if first is not None and first > since else None,
    )


def get_admin_overview(session: Session) -> AdminOverviewResponse:
    repository = AdminRepository(session)
    now = datetime.now(timezone.utc)
    # The datetime column requires timezone-aware values (stored as UTC).
    today = datetime.combine(now.date(), time.min, tzinfo=timezone.utc)
    tomorrow = today + timedelta(days=1)
    trend_start = today - timedelta(days=TREND_DAYS - 1)
    kpi_start = tomorrow - timedelta(days=KPI_DAYS)
    prev_start = kpi_start - timedelta(days=KPI_DAYS)

    total, admins, inactive, active_admins = repository.get_user_counts()
    top = repository.get_top_users(trend_start, TOP_USERS)
    idle_sample = repository.get_idle_users(trend_start, IDLE_SAMPLE)

    return AdminOverviewResponse(
        generated_at=now.isoformat(),
        trend_days=TREND_DAYS,
        kpi_days=KPI_DAYS,
        users=UserCounts(
            total=total, admins=admins, inactive=inactive,
            # Account mix for the overview bar: these three add up to total.
            active_admins=active_admins, active_users=total - inactive - active_admins,
        ),
        last_period=_window(repository, kpi_start, tomorrow),
        previous_period=_window(repository, prev_start, kpi_start),
        daily=_daily(repository, trend_start),
        top_users=[TopUser(**_user_brief(u).model_dump(), searches=n) for u, n in top],
        idle_users=IdleUsers(
            count=repository.count_idle_users(trend_start),
            sample=[_user_brief(u) for u in idle_sample],
        ),
        recent_errors=[
            RecentError(id=rid, query=q, code=code, label=_label(code),
                        created_at=_iso_utc(created), username=username)
            for rid, q, code, created, username in repository.get_recent_errors(RECENT_ERRORS)
        ],
        error_causes=_merge_causes(repository.get_error_causes(trend_start)),
        gemini_cost=_gemini_cost(repository, trend_start, now),
    )
