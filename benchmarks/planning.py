"""Greedy against constraint solving on random, busy fortnights: python -m benchmarks.planning"""
from __future__ import annotations

import os
import random
import time
from datetime import datetime, timedelta

os.environ.setdefault("LIFE_OS_DB_URL", "sqlite:///:memory:")

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app import academic_models, context_models, models, os_models  # noqa: E402, F401
from app.db import Base  # noqa: E402
from app.models import CalendarEvent, Task  # noqa: E402
from app.services import scheduler  # noqa: E402
from app.timeutil import local_tz  # noqa: E402


def world(seed: int, tasks: int, squeeze: float):
    rng, engine = random.Random(seed), create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db, mon = sessionmaker(bind=engine, expire_on_commit=False)(), datetime(2027, 2, 1, 8, tzinfo=local_tz())
    for d in range(14):
        for _ in range(rng.randint(1, 3)):
            s = mon + timedelta(days=d, hours=rng.randint(0, 11), minutes=rng.choice([0, 30]))
            db.add(CalendarEvent(title="busy", starts_at=s, ends_at=s + timedelta(hours=rng.choice([1, 1.5, 2, 3]))))
    for i in range(tasks):
        db.add(Task(title=f"t{i}", duration_minutes=rng.choice([45, 60, 90, 120, 180, 240]), priority=rng.randint(1, 5), deadline=mon + timedelta(days=rng.uniform(1, 14) * squeeze)))
    db.commit()
    return db, mon


def score(db, r):
    pr = {t.id: t.priority ** 2 for t in db.query(Task)}
    return sum(pr[b["task_id"]] * (b["ends_at"] - b["starts_at"]).total_seconds() / 3600 for b in r["blocks"])


if __name__ == "__main__":
    for label, n, squeeze in (("normal load", 14, 1.0), ("overloaded", 32, 0.7)):
        won = lost = 0
        g_total = s_total = 0.0
        times = []
        for seed in range(12):
            db, mon = world(seed, n, squeeze)
            g = scheduler.build_schedule(db, now=mon, persist=False, use_solver=False)
            t = time.perf_counter()
            s = scheduler.build_schedule(db, now=mon, persist=False)
            times.append(time.perf_counter() - t)
            a, b = score(db, g), score(db, s)
            g_total, s_total, won, lost = g_total + a, s_total + b, won + (b > a + 1e-6), lost + (b < a - 1e-6)
        print(f"{label}: priority-weighted hours placed, greedy {g_total:.0f}, solver {s_total:.0f} ({s_total / g_total - 1:+.1%}); solver better in {won}, worse in {lost} of 12; median {sorted(times)[6]:.1f} s")
