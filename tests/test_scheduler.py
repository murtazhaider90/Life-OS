from datetime import datetime, timedelta, timezone

import pytest
from hypothesis import HealthCheck, given, settings, strategies as st
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models import CalendarEvent, StudySession, Task
from app.os_models import ScheduleBlock
from app.services import prefs, scheduler
from app.services.calendar import export_ics, import_ics, occurrences
from app.timeutil import local_tz, to_local

TZ = local_tz()
MON = datetime(2027, 6, 7, 8, 0, tzinfo=TZ)  # British Summer Time


def ev(db, title, start, hours, **kw):
    row = CalendarEvent(title=title, starts_at=start, ends_at=start + timedelta(hours=hours), **kw)
    db.add(row); db.commit()
    return row


def task(db, title="T", minutes=60, **kw):
    row = Task(title=title, duration_minutes=minutes, **kw)
    db.add(row); db.commit()
    return row


def test_event_sent_in_utc_blocks_the_right_local_hours_in_summer(db):
    ev(db, "Lecture", datetime(2027, 6, 7, 9, 0, tzinfo=timezone.utc), 2)  # 10:00-12:00 London
    db.expire_all()
    task(db, minutes=480)
    r = scheduler.build_schedule(db, now=MON)
    for b in r["blocks"]:
        s = to_local(b["starts_at"])
        if s.date() == MON.date():
            assert not (s.hour in (10, 11) or (s.hour == 9 and to_local(b["ends_at"]).hour >= 10 and to_local(b["ends_at"]).minute > 0))


def test_repeating_event_keeps_wall_clock_time_across_clock_change(db):
    ev(db, "Wrestling", datetime(2026, 10, 19, 19, 0, tzinfo=TZ), 2, recurrence="FREQ=WEEKLY;BYDAY=MO,WE")
    occ = occurrences(db, datetime(2026, 10, 19, tzinfo=TZ), datetime(2026, 11, 2, tzinfo=TZ))
    assert len(occ) == 4 and {o.start.hour for o in occ} == {19}
    assert occ[0].start.utcoffset() != occ[-1].start.utcoffset()


def test_dependency_order_and_cycle_rejection(db):
    a, b = task(db, "report", 120, priority=5, deadline=MON + timedelta(days=3)), task(db, "experiment", 120, priority=1)
    scheduler.add_dependency(db, a.id, b.id)
    r = scheduler.build_schedule(db, now=MON)
    assert max(x["ends_at"] for x in r["blocks"] if x["task_id"] == b.id) <= min(x["starts_at"] for x in r["blocks"] if x["task_id"] == a.id)
    with pytest.raises(ValueError, match="wait for each other"):
        scheduler.add_dependency(db, b.id, a.id)


def test_infeasible_work_is_reported_and_protected_time_survives(db):
    task(db, "huge", 1800, priority=5, deadline=MON + timedelta(days=1))
    r = scheduler.build_schedule(db, now=MON)
    assert r["report"]["shortfall_minutes"] > 0 and r["report"]["at_risk"][0]["title"] == "huge"
    for b in r["blocks"]:
        s, e = to_local(b["starts_at"]), to_local(b["ends_at"])
        assert e <= s.replace(hour=12, minute=30) or s >= s.replace(hour=13, minute=15)
        assert s.hour >= 8


def test_missed_session_plus_new_commitment_replans(db):
    t = task(db, "CFD", 180, priority=4, deadline=MON + timedelta(days=2))
    first = scheduler.build_schedule(db, now=MON)
    later = max(to_local(first["blocks"][0]["ends_at"]), MON) + timedelta(minutes=30)
    ev(db, "Surprise meeting", later, 3)
    second = scheduler.build_schedule(db, now=later, reason="replan")
    assert second["report"]["missed"]
    assert all(b["starts_at"] >= later + timedelta(hours=3) for b in second["blocks"])
    assert sum((b["ends_at"] - b["starts_at"]).seconds // 60 for b in second["blocks"]) == 180
    assert db.query(ScheduleBlock).filter_by(status="missed").count() >= 1


def test_work_already_done_is_subtracted(db):
    t = task(db, minutes=120)
    db.add(StudySession(task_id=t.id, actual_start=MON - timedelta(hours=2), ended_at=MON - timedelta(hours=1), completed=True)); db.commit()
    assert scheduler.build_schedule(db, now=MON)["report"]["scheduled_minutes"] == 60


def test_pinned_block_stays_and_counts(db):
    t = task(db, minutes=120)
    at = MON + timedelta(days=1, hours=6)
    scheduler.pin_block(db, t, at, 60)
    r = scheduler.build_schedule(db, now=MON)
    assert [b for b in r["blocks"] if b["pinned"]][0]["starts_at"] == at
    assert r["report"]["scheduled_minutes"] == 120


def test_estimate_bias_needs_five_examples(db):
    for i in range(6):
        t = task(db, f"d{i}", 60, completed=True)
        db.add(StudySession(task_id=t.id, actual_start=MON, ended_at=MON + timedelta(minutes=120))); db.commit()
        bias = scheduler.estimate_bias(db)
        assert bias["applied"] is (i >= 4)
    assert 1.3 < bias["factor"] < 2


def test_ics_round_trip_is_idempotent(db):
    ics = b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:x\r\nBEGIN:VEVENT\r\nUID:1\r\nSUMMARY:Lecture\r\nDTSTART;TZID=Europe/London:20270607T100000\r\nDTEND;TZID=Europe/London:20270607T120000\r\nRRULE:FREQ=WEEKLY;COUNT=3\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
    assert import_ics(db, ics)["created"] == 1
    again = import_ics(db, ics)
    assert (again["created"], again["updated"]) == (0, 1)
    assert len(occurrences(db, MON, MON + timedelta(days=30))) == 3
    with pytest.raises(ValueError):
        import_ics(db, b"not a calendar")
    assert b"VCALENDAR" in export_ics(db)


@settings(max_examples=40, deadline=None, suppress_health_check=list(HealthCheck))
@given(
    events=st.lists(st.tuples(st.integers(0, 6 * 24 * 4), st.integers(1, 16)), max_size=12),
    tasks=st.lists(st.tuples(st.integers(5, 480), st.integers(1, 5), st.one_of(st.none(), st.integers(-10, 200))), min_size=1, max_size=9),
    solver=st.booleans(), offset=st.integers(0, 90),
)
def test_never_overlaps_property(events, tasks, solver, offset):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine, expire_on_commit=False)() as db:
        prefs.save(db, {"horizon_days": 6})
        for a, n in events:
            db.add(CalendarEvent(title="e", starts_at=MON + timedelta(minutes=15 * a + 7), ends_at=MON + timedelta(minutes=15 * (a + n) + 7)))
        for m, p, h in tasks:
            db.add(Task(title="t", duration_minutes=m, priority=p, deadline=None if h is None else MON + timedelta(hours=h)))
        db.commit()
        now = MON + timedelta(minutes=offset)
        r = scheduler.build_schedule(db, now=now, use_solver=solver, seconds=0.5)
        blocks = sorted(r["blocks"], key=lambda b: b["starts_at"])
        for x, y in zip(blocks, blocks[1:]):
            assert y["starts_at"] >= x["ends_at"]
        for b in blocks:
            assert b["starts_at"] >= now
            for a, n in events:
                assert b["ends_at"] <= MON + timedelta(minutes=15 * a + 7) or b["starts_at"] >= MON + timedelta(minutes=15 * (a + n) + 7)


def test_travelling_moves_the_day_but_not_the_lecture(db):
    from app.config import get_settings

    s, home = get_settings(), get_settings().timezone
    ev(db, "Lecture", datetime(2027, 2, 1, 10, 0, tzinfo=TZ), 1, recurrence="FREQ=WEEKLY")
    try:
        prefs.save(db, {"timezone": "Asia/Karachi"})
        occ = occurrences(db, datetime(2027, 3, 1, tzinfo=timezone.utc), datetime(2027, 4, 10, tzinfo=timezone.utc))
        assert {o.start.hour for o in occ if o.start.month == 3 and o.start.day < 28} == {15}
        assert {o.start.hour for o in occ if o.start > datetime(2027, 3, 29, tzinfo=timezone.utc)} == {14}  # BST at home
        task(db, minutes=60)
        first = scheduler.build_schedule(db, now=datetime(2027, 2, 2, 1, 0, tzinfo=timezone.utc))["blocks"][0]
        assert to_local(first["starts_at"]).hour >= 8 and str(to_local(first["starts_at"]).tzinfo) == "Asia/Karachi"
    finally:
        s.timezone = home
