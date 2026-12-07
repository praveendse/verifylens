"""Locust scenarios against loadtest/server.py (fake pipeline). See README there.

    locust -f loadtest/locustfile.py --host http://127.0.0.1:8100 \
        --headless -u 30 -r 10 -t 60s

429 (rate limit) and 503 (busy) are expected under load: they are counted
as successes under their own names, so Locust's failures are real faults.
"""
import itertools
import uuid

from locust import HttpUser, between, task

PASSWORD = "loadtest-password-123"
_ids = itertools.count()
HOT_TOPIC = "Eiffel Tower"  # every user searches it: tests the per-key lock


class Searcher(HttpUser):
    wait_time = between(0.5, 2)

    def on_start(self):
        name = f"loadtest{next(_ids) % 50}"
        resp = self.client.post("/api/v1/auth/login",
                                data={"username": name, "password": PASSWORD}, name="login")
        resp.raise_for_status()
        self.headers = {"Authorization": f"Bearer {resp.json()['access_token']}"}

    def _search(self, topic: str, label: str):
        with self.client.post("/api/v1/search", json={"topic": topic, "mode": "standard"},
                              headers=self.headers, name=label, catch_response=True) as resp:
            if resp.status_code == 200:
                resp.success()
            elif resp.status_code in (429, 503):
                resp.success()
                self.environment.events.request.fire(
                    request_type="POST", name=f"{label} [{resp.status_code}]",
                    response_time=resp.elapsed.total_seconds() * 1000,
                    response_length=0, exception=None, context={},
                )
            else:
                resp.failure(f"{resp.status_code}: {resp.text[:200]}")

    @task(3)
    def same_topic(self):
        self._search(HOT_TOPIC, "search: same topic")

    @task(2)
    def new_topic(self):
        self._search(f"Topic {uuid.uuid4().hex[:8]}", "search: new topic")

    @task(4)
    def history(self):
        # Reads while searches write: WAL keeps these fast.
        self.client.get("/api/v1/history", headers=self.headers, name="history")
