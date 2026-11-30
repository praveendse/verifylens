"""Synthetic history for benchmarks (run inside the container, as the app user):
    docker exec -i -w /app/backend <ctr> python - <N> < scripts/seed.py
Adds N SUCCESS records for user "vlxadmin". Deterministic content, no real data.
"""
import json
import sys

sys.path.insert(0, "/app/backend")
from sqlmodel import Session, select  # noqa: E402

from app.infra.db.database import engine  # noqa: E402
from app.infra.db.models import SearchRecord, User  # noqa: E402

n = int(sys.argv[1]) if len(sys.argv) > 1 else 200
topics = ["Eiffel Tower", "Sri Lanka", "Moon landing", "BMW", "Tea", "Colombo", "Python", "World War II"]
with Session(engine) as s:
    admin = s.exec(select(User).where(User.username == "vlxadmin")).one()
    for i in range(n):
        t = topics[i % len(topics)]
        s.add(SearchRecord(
            query=f"{t} #{i}", article_title=t, source_url=f"https://en.wikipedia.org/wiki/{t.replace(' ', '_')}",
            image_url="https://upload.wikimedia.org/x.jpg", fields_json=json.dumps({"k": "v" * 40}),
            status="SUCCESS", matches=i % 3 != 0, report_markdown=("# Report\n" + "lorem ipsum " * 150),
            user_id=admin.id, verification_mode="standard",
        ))
    s.commit()
    total = len(s.exec(select(SearchRecord)).all())
print(json.dumps({"added": n, "total_records": total}))
