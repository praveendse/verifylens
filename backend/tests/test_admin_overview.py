"""Admin overview endpoint (Admin > Overview tab).

Reuses the isolated temp-DB fixture from test_history_paging (superadmin,
alice, bob). Records are inserted with explicit created_at values so the
7-day / 30-day windows are tested deterministically.
"""
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session

from app.infra.db.models import GeminiCall, SearchRecord, User
from test_history_paging import api, login, user_id  # noqa: F401  (api is a fixture)

URL = "/api/v1/admin/overview"


def add(engine, owner, days_ago, status="SUCCESS", matches=True, error=None, query="Topic"):
    created = datetime.now(timezone.utc) - timedelta(days=days_ago)
    with Session(engine) as session:
        session.add(SearchRecord(query=query, status=status, matches=matches, error_message=error,
                                 user_id=owner, created_at=created))
        session.commit()


def overview(client):
    resp = client.get(URL, headers=login(client, "superadmin"))
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_admin_only(api):
    client, _ = api
    assert client.get(URL).status_code == 401
    assert client.get(URL, headers=login(client, "alice")).status_code == 403


def test_empty_database_is_all_zeros(api):
    client, _ = api
    data = overview(client)
    assert data["users"] == {"total": 3, "admins": 1, "inactive": 0, "active_admins": 1, "active_users": 2}
    assert data["last_period"]["total"] == 0 and data["last_period"]["active_users"] == 0
    assert len(data["daily"]) == 30 and all(d["match"] == d["error"] == 0 for d in data["daily"])
    assert data["top_users"] == [] and data["recent_errors"] == [] and data["error_causes"] == []
    assert data["idle_users"]["count"] == 3
    cost = data["gemini_cost"]
    assert cost["total_usd"] == cost["month_projected_usd"] == 0 and cost["requests"] == 0
    assert cost["avg_per_search_usd"] is None and cost["tracked_since"] is None


def test_user_counts_include_inactive(api):
    client, engine = api
    with Session(engine) as session:
        session.add(User(username="carol", hashed_password="x", role="user", is_active=False))
        session.add(User(username="dave", hashed_password="x", role="admin", is_active=False))
        session.commit()
    users = overview(client)["users"]
    assert users == {"total": 5, "admins": 2, "inactive": 2, "active_admins": 1, "active_users": 2}
    # The account-mix parts always add up to the total.
    assert users["active_users"] + users["active_admins"] + users["inactive"] == users["total"]


def test_periods_and_outcome_buckets(api):
    client, engine = api
    alice, bob = user_id(engine, "alice"), user_id(engine, "bob")
    add(engine, alice, 0)                                   # last 7 days: match
    add(engine, alice, 2, matches=False)                    # no match
    add(engine, bob, 3, status="ERROR", matches=None, error="TimeoutError")
    add(engine, bob, 9)                                     # previous 7 days
    add(engine, bob, 40)                                    # outside every window
    data = overview(client)
    last, prev = data["last_period"], data["previous_period"]
    assert (last["total"], last["match"], last["no_match"], last["error"]) == (3, 1, 1, 1)
    assert last["active_users"] == 2
    assert (prev["total"], prev["match"], prev["active_users"]) == (1, 1, 1)
    # The daily series covers 30 days, so the 40-day-old record is excluded.
    assert sum(d["match"] + d["no_match"] + d["error"] + d["other"] for d in data["daily"]) == 4
    assert data["daily"][-1]["date"] == datetime.now(timezone.utc).date().isoformat()


def test_top_users_and_idle_accounts(api):
    client, engine = api
    alice, bob = user_id(engine, "alice"), user_id(engine, "bob")
    for _ in range(3):
        add(engine, alice, 1)
    add(engine, bob, 1)
    data = overview(client)
    assert [(u["username"], u["searches"]) for u in data["top_users"]] == [("alice", 3), ("bob", 1)]
    # superadmin is active and hasn't searched in 30 days.
    assert data["idle_users"]["count"] == 1
    assert [u["username"] for u in data["idle_users"]["sample"]] == ["superadmin"]


def test_inactive_accounts_are_not_counted_as_idle(api):
    client, engine = api
    with Session(engine) as session:
        session.add(User(username="carol", hashed_password="x", role="user", is_active=False))
        session.commit()
    names = [u["username"] for u in overview(client)["idle_users"]["sample"]]
    assert "carol" not in names


def test_recent_errors_and_causes(api):
    client, engine = api
    alice = user_id(engine, "alice")
    add(engine, alice, 1, status="ERROR", matches=None, error="TimeoutError", query="BMW")
    add(engine, alice, 1, status="ERROR", matches=None, error="TimeoutError", query="Tea")
    add(engine, None, 1, status="ERROR", matches=None, error="GeminiVerificationError", query="Moon")
    data = overview(client)
    newest = data["recent_errors"][0]
    assert (newest["query"], newest["username"], newest["code"]) == ("Moon", None, "GeminiVerificationError")
    assert newest["label"] == "Image check gave no usable answer"
    assert newest["created_at"].endswith("+00:00")
    assert data["error_causes"][0] == {"code": "TimeoutError", "label": "Wikipedia didn't respond", "count": 2}


def test_old_and_new_error_codes_share_one_cause(api):
    client, engine = api
    alice = user_id(engine, "alice")
    add(engine, alice, 1, status="ERROR", matches=None, error="ValueError", query="gtr")
    add(engine, alice, 1, status="ERROR", matches=None, error="no_image", query="benz")
    causes = overview(client)["error_causes"]
    assert [(c["label"], c["count"]) for c in causes] == [("Article has no image", 2)]


def add_call(engine, days_ago=0, cost=0.0, mode="standard", ok=True, accepted=True, search=None,
             created=None):
    created = created or datetime.now(timezone.utc) - timedelta(days=days_ago)
    with Session(engine) as session:
        session.add(GeminiCall(model="gemini-3.5-flash-lite", purpose="verify", mode=mode, ok=ok,
                               accepted=accepted, cost_usd=cost, search_id=search, created_at=created))
        session.commit()


def test_gemini_cost_parts_average_and_cache_savings(api):
    client, engine = api
    add_call(engine, 40, cost=9.0, search=1)                     # outside the 30 days, but the first row
    add_call(engine, 5, cost=0.002, search=2)                    # standard search
    add_call(engine, 4, cost=0.001, accepted=False, search=3)    # rejected answer, then...
    add_call(engine, 4, cost=0.002, search=3)                    # ...accepted
    add_call(engine, 2, cost=0.003, mode="thorough", search=4)   # Super: describe + verify
    add_call(engine, 2, cost=0.003, mode="thorough", search=4)
    add_call(engine, 1, cost=0.0, ok=False, accepted=False)      # failed request
    add_call(engine, 1, cost=None, search=5)                     # model without a price
    alice = user_id(engine, "alice")
    with Session(engine) as session:
        for mode in ("standard", "standard", "thorough"):
            session.add(SearchRecord(query="Cached", status="SUCCESS", matches=True, user_id=alice,
                                     verification_mode=mode, verdict_cached=True))
        session.commit()

    cost = overview(client)["gemini_cost"]
    assert cost["standard_usd"] == pytest.approx(0.004)
    assert cost["super_usd"] == pytest.approx(0.006)
    assert cost["wasted_usd"] == pytest.approx(0.001)
    assert cost["total_usd"] == pytest.approx(0.011)
    assert (cost["requests"], cost["failed"], cost["unpriced"]) == (7, 1, 1)
    # Searches 2, 3, 4 and 5 called Gemini: $0.011 / 4.
    assert cost["searches"] == 4 and cost["avg_per_search_usd"] == pytest.approx(0.011 / 4)
    # Standard: $0.005 over searches 2, 3, 5; Super: $0.006 for search 4.
    assert cost["cache_hits"] == 3
    assert cost["cache_saved_usd"] == pytest.approx(2 * 0.005 / 3 + 0.006)
    assert cost["tracked_since"] is None  # recording covers the whole window


def test_month_projection_uses_daily_rate():
    from app.services.admin_service import _month_projection

    class Repo:
        def sum_gemini_cost(self, since):
            return 3.0

    now = datetime(2026, 11, 11, tzinfo=timezone.utc)                  # 10 days into November
    assert _month_projection(Repo(), now, None) == (3.0, pytest.approx(9.0))  # $0.30/day x 30
    # Recording started on the 6th: 5 days of data.
    started = datetime(2026, 11, 6, tzinfo=timezone.utc)
    assert _month_projection(Repo(), now, started)[1] == pytest.approx(18.0)
    # Less than a day of data counts as one day.
    assert _month_projection(Repo(), now, now)[1] == pytest.approx(90.0)


def test_gemini_cost_tracked_since_when_recording_started_recently(api):
    client, engine = api
    add_call(engine, 3, cost=0.01)
    since = overview(client)["gemini_cost"]["tracked_since"]
    assert since is not None and since.endswith("+00:00")
