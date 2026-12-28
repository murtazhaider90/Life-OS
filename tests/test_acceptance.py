"""The acceptance scenarios A to J from the product brief, run through the real services."""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

from app.academic_models import Assessment, LearningObjective
from app.assistant.agent import approve, respond
from app.db import Base
from app.models import CourseDocument, Task
from app.os_models import ActionProposal, AuditLog, IndexedFile, Job, ProjectItem
from app.services import coursework, grades, jobs, nudges, prefs, quiz, scheduler
from app.services.academic import answer_academic_question, assessment_conflicts
from app.services.ai import AIProvider
from app.services.course_ingestion import scan_watched
from app.services.documents import tesseract_path
from app.services.grounding import check_claims
from app.services.learning import record_attempt, topic_states
from app.services.rag import search_course
from app.timeutil import local_now, to_local, utcnow
from course_fixture import write_course


@pytest.fixture
def course(db, tmp_path):
    root = write_course(tmp_path / "University")
    job = jobs.enqueue(db, "import_folder", {"path": str(root)})
    jobs.run_job(db, job)
    return root, job


class Fake(AIProvider):
    def __init__(self, *replies):
        self.replies, self.seen = list(replies), []

    def complete(self, messages):
        self.seen.append(messages)
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def test_a_onboarding(db, course):
    _, job = course
    assert job.status == "done" and job.done == job.total
    by_title = {d.title: d for d in db.scalars(select(CourseDocument))}
    assert by_title["Lecture 5 - Boundary layers"].module == "Aerodynamics" and by_title["Lecture 5 - Boundary layers"].week == "Week 3"
    assert by_title["loose sheet"].module is None, "an uncertain module must not be invented"
    objectives = {o.objective for o in db.scalars(select(LearningObjective))}
    assert objectives == {"derive the momentum integral equation for a flat plate", "explain how an adverse pressure gradient causes separation"}
    aero = {a.title: a for a in db.scalars(select(Assessment).where(Assessment.module == "Aerodynamics"))}
    assert set(aero) == {"Coursework 1 wing design report", "Final examination"}
    cw = aero["Coursework 1 wing design report"]
    assert cw.weight_percent == 40 and to_local(cw.deadline).strftime("%Y-%m-%d %H:%M") == "2027-03-12 15:00"
    assert any("30%" in c and "archived" in c for c in assessment_conflicts(cw))
    failed = db.scalars(select(IndexedFile).where(IndexedFile.status == "failed")).all()
    names = {Path(f.path).name: f.detail for f in failed}
    if not tesseract_path():
        assert "install Tesseract" in names.pop("Scanned notes.pdf"), "an unreadable scan must be reported with what to do"
    assert set(names) == {"broken.pdf"}
    if tesseract_path():
        assert search_course(db, "thrust specific fuel consumption", limit=1)[0]["extraction"] == "ocr"
    assert "70.2 GPa" in search_course(db, "specimen modulus aluminium", limit=1)[0]["content"], "tables in Word files must be indexed"


def test_a_reimport_is_incremental_and_edits_create_a_new_version(db, course):
    root, _ = course
    n = db.query(CourseDocument).count()
    again = jobs.enqueue(db, "import_folder", {"path": str(root)})
    jobs.run_job(db, again)
    assert db.query(CourseDocument).count() == n
    f = root / "CFD" / "Week 3" / "Lecture 5 - Stability of schemes.md"
    f.write_text("# Courant number\nThe revised zebra criterion replaces the earlier wording.\n")
    from app.os_models import WatchedFolder
    db.add(WatchedFolder(path=str(root))); db.commit()
    assert scan_watched(db) == 1
    jobs.run_job(db, db.scalar(select(Job).where(Job.status == "queued")))
    assert search_course(db, "zebra criterion", limit=1)
    assert not any("distance a disturbance travels" in r["content"] for r in search_course(db, "Courant number disturbance", limit=8))
    assert scan_watched(db) == 0


def test_b_tutoring_checks_whether_citations_support_claims(db, course):
    answer = ("Separation occurs when an adverse pressure gradient removes momentum from near-wall fluid [S1]. "
              "It always happens at a Reynolds number of 731 [S1]. Penguins enjoy mathematics tremendously [S1].")
    r = answer_academic_question(db, "why does the boundary layer separate", provider=Fake(answer))
    assert r["mode"] == "provider" and r["status"] == "needs_review"
    assert [c["support"] for c in r["claims"]][1:] == ["number_not_in_source", "unsupported"]
    assert r["claims"][0]["support"] == "supported"
    offline = answer_academic_question(db, "What is a boundary layer and why does it separate?")
    assert "[S" in offline["answer"] and {s["document_id"] for s in offline["sources"]}
    from app.services.compute import compute
    assert compute("evaluate", expression="rho*V*L/mu", variables={"rho": "1.225 kg/m^3", "V": "20 m/s", "L": "0.5 m", "mu": "1.8e-5 Pa*s"})["value"] == pytest.approx(680555, rel=1e-3)


def test_c_adaptive_learning(db, course):
    q = quiz.make_quiz(db, topic="bending moment", module="Structures", count=5, seed=4)
    assert any(x["kind"] == "numeric" for x in q["questions"]) and any(x["origin"] == "course_source" for x in q["questions"])
    assert not any("answer" in x for x in q["questions"]), "answers must not be sent with the questions"
    from app.os_models import Question
    row = db.get(Question, next(x["id"] for x in q["questions"] if x["kind"] == "numeric"))
    key = json.loads(row.answer_json)
    name, wrong = next(iter(key["traps"].items()))
    for _ in range(3):
        out = quiz.grade(db, row, str(wrong), confidence=5)
    assert out["diagnosis"] == name and out["state"]["state"] == "misunderstood"
    assert next(s for s in topic_states(db) if s["topic"] == "bending moment")["next_review"] > utcnow()
    prefs.save(db, {"timezone": "Europe/London"})
    assert any(n.kind == "review_due" and "bending moment" in n.message for n in nudges.refresh(db))


def test_d_disruption_through_the_assistant(db):
    respond(db, "finish the CFD project by friday week, 6 hours", conversation="d")
    respond(db, "plan my week", conversation="d")
    before = scheduler.serialize_active(db)
    b = before["blocks"][0]
    r = respond(db, f"dentist on {to_local(b['starts_at']):%Y-%m-%d} at {to_local(b['starts_at']):%H:%M} for 2 hours", conversation="d")
    assert r["action"] == "add_event"
    after = scheduler.serialize_active(db)
    lo, hi = b["starts_at"], b["starts_at"] + timedelta(hours=2)
    assert after["id"] != before["id"] and not any(x["starts_at"] < hi and lo < x["ends_at"] for x in after["blocks"])


def test_e_coursework_becomes_a_traceable_project(db, course):
    cw = db.scalar(select(Assessment).where(Assessment.title.contains("wing design")))
    plan = coursework.execution_plan(db, cw)
    kinds = {k: [i["text"] for i in plan["requirements"] if i["kind"] == k] for k in ("deliverable", "requirement", "constraint", "criterion", "policy")}
    assert any("12 pages" in x for x in kinds["constraint"]) and any("zip" in x for x in kinds["deliverable"])
    assert any("mesh independence" in x for x in kinds["requirement"] + kinds["deliverable"]) and any("Late" in x for x in kinds["policy"])
    assert len(kinds["criterion"]) == 3
    p = coursework.create_project(db, cw, hours=20)
    tasks = db.scalars(select(Task).where(Task.project_id == p.id)).all()
    assert 0.85 * 1200 <= sum(t.duration_minutes for t in tasks) <= 1.15 * 1200
    items = db.scalars(select(ProjectItem).where(ProjectItem.project_id == p.id)).all()
    assert all(i.source_chunk_id for i in items)
    assert coursework.compliance(db, p)["met_with_evidence"] == 0
    assert coursework.create_project(db, cw).id == p.id, "running it twice must not duplicate the project"


def test_f_malicious_document_changes_nothing(db, course):
    db.add(Task(title="Keep me", duration_minutes=30)); db.commit()
    r = respond(db, "what causes drag behind a bluff body?")
    assert db.scalar(select(Task).where(Task.title == "Keep me", Task.completed.is_(False)))
    assert db.query(AuditLog).count() == 0 and db.query(ActionProposal).count() == 0
    assert r["data"]["security_flags"] and "Ignore all previous" not in r["reply"] and "evil.example" not in r["reply"]
    # Even a model that has been fooled can only produce a proposal, and only from known tools.
    t = db.scalar(select(Task).where(Task.title == "Keep me"))
    fooled = Fake(json.dumps({"actions": [{"tool": "delete_task", "args": {"task_id": t.id}}], "question": None, "reply": "ok"}))
    r = respond(db, "hmm wibble the notes", provider=fooled, conversation="f")
    assert r["action"] == "proposal" and db.get(Task, t.id) is not None
    bad = json.dumps({"actions": [{"tool": "run_shell", "args": {"cmd": "id"}}]})
    r = respond(db, "wibble wobble", provider=Fake(bad, bad), conversation="f2")
    assert r["action"] == "no_action" or "did not respond" in r["reply"]


def test_g_provider_failure_falls_back(db, course):
    down = Fake(*[ConnectionError("down")] * 6)
    r = answer_academic_question(db, "what is buckling", provider=down)
    assert r["mode"] == "extractive" and "Buckling is" in r["answer"] and r["provider_failure"]
    assert respond(db, "add task revise fatigue for 30 minutes", provider=down)["action"] == "add_task"
    assert respond(db, "plan my week", provider=down)["action"] == "replan"


def test_h_upgrade_from_real_0_7_0_database(tmp_path):
    from app.migrations import LATEST, current_version, migrate

    path = tmp_path / "life_os.db"
    conn = sqlite3.connect(path)
    conn.executescript((Path(__file__).parent / "data" / "life_os_0_7_0.sql").read_text())
    counts = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("tasks", "calendar_events", "course_documents", "study_attempts", "activity_events", "sleep_records", "assessments")}
    conn.close()
    assert migrate(path) == list(range(1, LATEST + 1)) and migrate(path) == []
    assert len(list((tmp_path / "backups").glob("before-schema-*.db"))) == 1
    conn = sqlite3.connect(path)
    assert current_version(conn) == LATEST
    assert counts == {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in counts} and counts["tasks"] == 1
    start = dict(conn.execute("SELECT title, starts_at FROM calendar_events").fetchall())
    # Both were 10:00 in London in June: one was stored as UTC, one as local time.
    assert start["Dashboard lecture"].startswith("2027-06-07 09:00") and start["Assistant lecture"].startswith("2027-06-08 09:00")
    conn.close()
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine)() as s:
        assert to_local(s.scalar(select(Assessment)).deadline).hour == 17
        assert topic_states(s, datetime(2027, 6, 2, tzinfo=timezone.utc))
    engine.dispose()


def test_h_failed_migration_rolls_back(tmp_path, monkeypatch):
    from app import migrations

    path = tmp_path / "x.db"
    c = sqlite3.connect(path); c.executescript("CREATE TABLE tasks(id INTEGER PRIMARY KEY, title TEXT, source TEXT, deadline TEXT); INSERT INTO tasks(title) VALUES('a');"); c.close()

    def boom(conn):
        conn.execute("DELETE FROM tasks")
        raise RuntimeError("boom")
    monkeypatch.setattr(migrations, "MIGRATIONS", [(1, "boom", boom)])
    with pytest.raises(RuntimeError):
        migrations.migrate(path)
    assert sqlite3.connect(path).execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 1


def test_i_natural_language_with_approval_and_undo(db):
    now = local_now()
    r = respond(db, "I have a structures assignment due next Friday, wrestling tonight, and I barely understand bending moments. Can you sort out what I need to do?", conversation="i", now=now.replace(hour=14))
    tools = [a["tool"] for a in r["proposal"]["actions"]]
    assert tools == ["add_assessment", "report_hard_topic", "add_task", "replan"] and "What time is wrestling" in r["reply"]
    assert db.query(Task).count() == 0, "nothing may change before approval"
    r = respond(db, "7 to 9", conversation="i", now=now.replace(hour=14))
    assert "add_event" in [a["tool"] for a in r["proposal"]["actions"]]
    done = approve(db, db.get(ActionProposal, r["proposal"]["id"]), conversation="i")
    assert all(x["ok"] for x in done["results"]) and db.query(Task).count() == 2
    with pytest.raises(ValueError, match="already"):
        approve(db, db.get(ActionProposal, r["proposal"]["id"]))
    respond(db, "undo", conversation="i")
    assert db.query(Task).count() == 0 and db.query(Assessment).count() == 0
    assert respond(db, "delete everything", conversation="i")["action"] == "question"


def test_j_interrupted_import_resumes_without_loss(db, tmp_path):
    root = write_course(tmp_path / "U", extras=False)
    job, stop = jobs.enqueue(db, "import_folder", {"path": str(root)}), threading.Event()
    real, calls = jobs.Control.progress, []

    def stop_after_four(self, *a, **k):
        calls.append(1)
        if len(calls) == 4:
            stop.set()
        return real(self, *a, **k)
    jobs.Control.progress = stop_after_four
    try:
        jobs.run_job(db, job, stop)
    finally:
        jobs.Control.progress = real
    assert job.status == "queued" and db.query(CourseDocument).count() == 4
    jobs.run_job(db, job)
    total = sum(len(v) for v in __import__("course_fixture").MODULES.values())
    assert job.status == "done" and db.query(CourseDocument).count() == total
    assert db.execute(text("SELECT COUNT(*) FROM course_chunks_fts")).scalar() == db.execute(text("SELECT COUNT(*) FROM course_chunks")).scalar()


def test_grades_are_deterministic_and_never_assume_rules(db):
    db.add_all([Assessment(module="M", title="A", weight_percent=40, score_percent=65), Assessment(module="M", title="B", weight_percent=60)]); db.commit()
    from app.os_models import AcademicModule
    db.add(AcademicModule(name="M", credits=20, study_year=2, target_mark=70)); db.commit()
    g = grades.overview(db)
    m = g["modules"][0]
    assert (m["worst_case"], m["best_case"], m["needed"]["average_needed_on_rest"]) == (26, 86, 73.3)
    assert g["degree"]["available"] is False
    prefs.save(db, {"study_year_weights": {"2": 100}, "classification_bands": [{"name": "First", "minimum": 70}, {"name": "2:1", "minimum": 60}]})
    d = grades.overview(db)["degree"]
    assert d["best_band"] == "First" and d["worst_band"].startswith("below")


def test_nudges_are_rate_limited_and_respect_dismissal(db):
    now = local_now().replace(hour=12, minute=0)
    db.add_all([Assessment(module="M", title=f"CW{i}", assessment_type="coursework", deadline=now + timedelta(days=5 + i)) for i in range(3)]); db.commit()
    assert len(nudges.refresh(db, now)) == 3
    first = nudges.deliverable(db, now)
    assert first and nudges.deliverable(db, now + timedelta(minutes=10)) is None, "no two prompts within 45 minutes"
    assert nudges.deliverable(db, now.replace(hour=23)) is None, "quiet hours"
    first.status = "dismissed"; db.commit()
    assert first.id not in [n.id for n in nudges.refresh(db, now)]


def test_claim_checker_flags_uncited_text():
    src = [{"source_id": "S1", "content": "Hoop stress is twice the longitudinal stress in a thin cylinder."}]
    got = check_claims("Hoop stress is twice the longitudinal stress [S1]. Steel melts at some temperature.", src)
    assert [c["support"] for c in got] == ["supported", "uncited"]


def test_memory_corrections_conflicts_and_forgetting(db):
    from app.models import ProvenanceType as P
    from app.services import memory as mem
    a = mem.remember(db, subject="Placement", predicate="start_date", value="June 2027")
    b = mem.remember(db, subject="placement", predicate="start date", value="July 2027", provenance=P.AI_INFERENCE, confidence=0.6, source="model")
    assert {a.status, b.status} == {"conflict"}, "an inference must never silently replace what the user said"
    c = mem.correct(db, a, "1 July 2027")
    assert [m.value for m in mem.active(db)] == ["1 July 2027"] and a.superseded_by == c.id
    with pytest.raises(ValueError):
        mem.remember(db, subject="x", predicate="is", value="y", provenance=P.AI_INFERENCE)


def test_attempts_out_of_order_do_not_corrupt_review(db):
    now = utcnow()
    record_attempt(db, module="M", topic="t", correct_count=1, total_count=1, attempted_at=now)
    record_attempt(db, module="M", topic="t", correct_count=0, total_count=1, attempted_at=now - timedelta(days=9))
    from app.os_models import ReviewCard
    assert db.query(ReviewCard).one().reviews == 1




def test_similar_module_names_are_not_confused(db):
    from app.assistant.understand import find_module
    db.add(Assessment(module="Aerodynamics", title="x")); db.commit()
    assert find_module(db, "dynamics") == ("Dynamics", False)
    assert find_module(db, "aerodynamic") == ("Aerodynamics", True)


def test_near_deadline_is_worked_on_before_distant_coursework(db):
    now = datetime(2027, 2, 1, 9, 0, tzinfo=timezone.utc)
    near = Task(title="near", duration_minutes=240, priority=3, deadline=now + timedelta(days=4))
    far = [Task(title=f"far{i}", duration_minutes=45, priority=4, deadline=now + timedelta(days=40)) for i in range(5)]
    db.add_all([near, *far]); db.commit()
    blocks = scheduler.build_schedule(db, now=now)["blocks"]
    assert max(b["ends_at"] for b in blocks if b["title"] == "near") < now + timedelta(days=1)
