import random
from datetime import timedelta

import pytest

from app.academic_models import MistakeRecord
from app.models import StudyAttempt
from app.os_models import Question, ReviewCard
from app.services import quiz
from app.services.compute import compute
from app.services.learning import record_attempt, topic_states
from app.services.mathexpr import MathError, evaluate_units, to_sympy
from app.timeutil import utcnow


@pytest.mark.parametrize("t", quiz.T, ids=lambda t: t.id)
def test_every_template_is_dimensionally_sound_and_traps_are_distinct(t):
    for seed in range(12):
        made = quiz.instantiate(t, random.Random(seed))
        assert made["answer"]["value"] > 0 and "{" not in made["prompt"]
        for wrong in made["answer"]["traps"].values():
            assert abs(wrong / made["answer"]["value"] - 1) > 0.04


def _question(db, tid="ss_udl_moment"):
    made = quiz.instantiate(quiz.TEMPLATES[tid], random.Random(1))
    import json
    q = Question(fingerprint=str(random.random()), module="Structures", topic="Bending moments", kind="numeric", prompt=made["prompt"],
                 answer_json=json.dumps(made["answer"]), hints_json="[]", difficulty=2, origin="computed_template")
    db.add(q); db.commit()
    return q, made["answer"]


def test_grading_accepts_units_and_names_the_misconception(db):
    q, a = _question(db)
    assert quiz.grade(db, q, f"{a['value'] * 1000} N m")["correct"]
    assert quiz.grade(db, q, f"{a['value']}")["correct"]
    r = quiz.grade(db, q, f"{a['value'] * 2} kN m", confidence=5)
    assert not r["correct"] and "point-load" in r["diagnosis"]
    assert "different quantity" in quiz.grade(db, q, "12 MPa")["diagnosis"]
    assert db.query(MistakeRecord).count() == 2
    with pytest.raises(MathError):
        quiz.grade(db, q, "dunno!!")


def test_repeated_misconception_becomes_misunderstood_and_schedules_review(db):
    q, a = _question(db)
    for _ in range(3):
        out = quiz.grade(db, q, f"{a['value'] * 2}", confidence=5)
    assert out["state"]["state"] == "misunderstood"
    assert db.query(ReviewCard).one().due_at > utcnow()


def test_unmeasured_is_never_weak_and_demonstration_needs_two_days(db):
    now = utcnow()
    record_attempt(db, module="M", topic="one", correct_count=0, total_count=1, attempted_at=now)
    assert topic_states(db)[0]["state"] == "insufficient_evidence"
    record_attempt(db, module="M", topic="two", correct_count=10, total_count=10, attempted_at=now - timedelta(hours=1))
    assert next(s for s in topic_states(db) if s["topic"] == "two")["state"] == "developing"
    record_attempt(db, module="M", topic="three", correct_count=10, total_count=10, attempted_at=now - timedelta(days=2))
    record_attempt(db, module="M", topic="three", correct_count=10, total_count=10, attempted_at=now)
    assert next(s for s in topic_states(db) if s["topic"] == "three")["state"] == "demonstrated"
    late = next(s for s in topic_states(db, now + timedelta(days=200)) if s["topic"] == "three")
    assert late["state"] == "retrieval_due"


@pytest.mark.parametrize("bad", ["__import__('os').system('id')", "().__class__", "x.y", "[1,2]", "lambda: 1", "9**9**9", "open('x')", "'a'*9"])
def test_expressions_cannot_reach_python(bad):
    with pytest.raises(MathError):
        to_sympy(bad)
    with pytest.raises(MathError):
        evaluate_units(bad)


def test_compute_operations():
    assert compute("evaluate", expression="w*L^2/8", variables={"w": "5 kN/m", "L": "4 m"}, unit="kN m")["value"] == pytest.approx(10)
    assert "do not match" in compute("evaluate", expression="3 m + 2 s")["error"]
    assert compute("dimensions", equation="p = rho*V^2", variables={"p": "1 Pa", "rho": "1 kg/m^3", "V": "1 m/s"})["consistent"]
    assert not compute("dimensions", equation="p = rho*V", variables={"p": "1 Pa", "rho": "1 kg/m^3", "V": "1 m/s"})["consistent"]
    s = compute("solve", equations=["x^2 = 4", ], variables=["x"])
    assert s["checked"] and len(s["solutions"]) == 2
    wrong = compute("equivalent", steps=["(x+1)^2", "x^2+2*x+1", "x^2+x+1"])
    assert [x["equal"] for x in wrong["steps"]] == [True, False] and wrong["steps"][1]["counterexample"]
    osc = compute("ode", states={"x": {"rate": "v", "initial": 1}, "v": {"rate": "-x", "initial": 0}}, end=6.283185307)
    assert osc["points"][-1][1] == pytest.approx(1, abs=1e-6)
    assert compute("integrate", expression="x*exp(-x)", variable="x")["checked"]


def test_runaway_calculation_is_stopped():
    r = compute("integrate", expression="exp(sin(x**7))*log(x+cos(x**5))/(1+tan(x)**9)", variable="x", timeout=2)
    assert not r["ok"] and "stopped" in r["error"]
