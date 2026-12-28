"""Questions with checkable answers, graded deterministically where possible.

Numeric questions come from templates whose answer *and* whose typical wrong answers are
formulas. If a wrong answer matches one of those formulas, the misconception is known
rather than guessed. Text questions are drawn from the user's own sources.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import random
import re
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..academic_models import LearningObjective
from ..models import CourseChunk, CourseDocument, ProvenanceType, StudyAttempt
from ..os_models import Question
from .learning import note_mistake, record_attempt, topic_states
from .mathexpr import MathError, evaluate_units
from .rag import detect_untrusted_instructions, search_course


@dataclass(frozen=True)
class Template:
    id: str
    topics: tuple[str, ...]
    difficulty: int
    prompt: str
    params: dict           # name -> (choices, unit)
    answer: str
    unit: str
    hints: tuple[str, ...]
    method: str
    traps: dict = field(default_factory=dict)  # misconception -> wrong formula


T = [
    Template("ss_udl_moment", ("bending moment", "beam", "shear force"), 2,
             "A simply supported beam of span {L} carries a uniformly distributed load of {w} over its full length. Find the maximum bending moment.",
             {"L": ([2, 3, 4, 5, 6, 8], "m"), "w": ([2, 3, 4, 5, 6, 10], "kN/m")}, "w*L**2/8", "kN*m",
             ("Find the support reactions first.", "The maximum is where shear force is zero: mid-span."), "Reactions wL/2, then M = (wL/2)(L/2) − w(L/2)²/2 = wL²/8.",
             {"used the central point-load result (WL/4)": "w*L**2/4", "used the cantilever result (wL²/2)": "w*L**2/2", "used the fixed-end result (wL²/12)": "w*L**2/12"}),
    Template("ss_point_moment", ("bending moment", "beam", "shear force"), 1,
             "A simply supported beam of span {L} carries a single load of {W} at mid-span. Find the maximum bending moment.",
             {"L": ([2, 3, 4, 5, 6, 8], "m"), "W": ([4, 6, 10, 12, 15, 20], "kN")}, "W*L/4", "kN*m",
             ("Each support carries half the load.", "Take moments at the load."), "M = (W/2)(L/2) = WL/4.",
             {"used the full load instead of the reaction": "W*L/2", "used the cantilever result (WL)": "W*L", "used the distributed-load factor (1/8)": "W*L/8"}),
    Template("bending_stress", ("bending stress", "beam", "second moment of area", "bending moment"), 3,
             "A rectangular beam {b} wide and {h} deep carries a bending moment of {M}. Find the maximum bending stress.",
             {"b": ([30, 40, 50, 60], "mm"), "h": ([80, 100, 120, 150], "mm"), "M": ([2, 3, 5, 8], "kN*m")}, "6*M/(b*h**2)", "MPa",
             ("σ = My/I, with y measured from the neutral axis.", "I = bh³/12 and y = h/2."), "σ = M(h/2)/(bh³/12) = 6M/(bh²).",
             {"used the full depth for y": "12*M/(b*h**2)", "swapped width and depth": "6*M/(h*b**2)", "used I about the base (bh³/3)": "3*M/(2*b*h**2)"}),
    Template("euler_buckling", ("buckling", "column", "strut"), 3,
             "A pin-ended strut of length {L} has EI = {EI}. Find the Euler buckling load.",
             {"L": ([1, 1.5, 2, 2.5, 3], "m"), "EI": ([5, 8, 12, 20], "kN*m**2")}, "pi**2*EI/L**2", "kN",
             ("What is the effective length for pinned ends?", "P = π²EI/Le²."), "Pinned ends give Le = L, so P = π²EI/L².",
             {"used a fixed-fixed effective length (0.5L)": "4*pi**2*EI/L**2", "used a cantilever effective length (2L)": "pi**2*EI/(4*L**2)", "forgot to square the length": "pi**2*EI/(L*(1*m))"}),
    Template("hoop_stress", ("pressure vessel", "hoop stress", "thin wall"), 2,
             "A thin-walled cylinder of internal diameter {d} and wall thickness {t} holds a gauge pressure of {p}. Find the hoop stress.",
             {"d": ([0.5, 0.8, 1, 1.2], "m"), "t": ([4, 5, 8, 10], "mm"), "p": ([0.5, 1, 1.5, 2], "MPa")}, "p*d/(2*t)", "MPa",
             ("Cut the cylinder along its length and balance forces.",), "Pressure on the projected area pdL balances 2σtL, so σ = pd/(2t).",
             {"used diameter as radius": "p*d/t", "gave the longitudinal stress": "p*d/(4*t)"}),
    Template("reynolds", ("reynolds number", "boundary layer", "viscous", "turbulence"), 1,
             "Air with density {rho} and dynamic viscosity {mu} flows at {V} over a plate of length {c}. Find the Reynolds number at the trailing edge.",
             {"rho": ([1.0, 1.1, 1.225], "kg/m**3"), "mu": ([1.8e-5], "Pa*s"), "V": ([10, 20, 30, 50], "m/s"), "c": ([0.3, 0.5, 1.0, 1.5], "m")}, "rho*V*c/mu", "",
             ("It is a ratio of inertial to viscous effects.",), "Re = ρVc/μ.",
             {"left out density (used μ as if it were ν)": "V*c/mu*(1*kg/m**3)", "squared the velocity": "rho*V**2*c/mu/(1*m/s)"}),
    Template("bl_thickness", ("boundary layer", "laminar"), 3,
             "Laminar flow over a flat plate reaches Re = {Re} at x = {x}. Using the Blasius result δ ≈ 5x/√Re, find the boundary-layer thickness there.",
             {"Re": ([4e4, 9e4, 1.6e5, 2.5e5], ""), "x": ([0.2, 0.4, 0.5, 0.8], "m")}, "5*x/sqrt(Re)", "mm",
             ("Substitute, then convert to millimetres.",), "δ = 5x/√Re.", {"forgot the square root": "5*x/Re", "used the turbulent 1/5-power law": "0.37*x/Re**0.2"}),
    Template("bernoulli_pitot", ("bernoulli", "pitot", "dynamic pressure", "incompressible"), 2,
             "A pitot-static tube in air of density {rho} reads a pressure difference of {dp}. Assuming incompressible flow, find the airspeed.",
             {"rho": ([1.0, 1.1, 1.225], "kg/m**3"), "dp": ([200, 500, 800, 1200, 2000], "Pa")}, "sqrt(2*dp/rho)", "m/s",
             ("The difference is the dynamic pressure.",), "Δp = ½ρV², so V = √(2Δp/ρ).", {"left out the factor of 2": "sqrt(dp/rho)"}),
    Template("lift", ("lift", "airfoil", "aerofoil", "wing"), 1,
             "A wing of area {S} flies at {V} in air of density {rho} with CL = {CL}. Find the lift.",
             {"S": ([10, 16, 20, 30], "m**2"), "V": ([40, 50, 60, 80], "m/s"), "rho": ([1.0, 1.225], "kg/m**3"), "CL": ([0.4, 0.5, 0.8, 1.1], "")}, "rho*V**2*S*CL/2", "kN",
             ("Lift is dynamic pressure × area × CL.",), "L = ½ρV²SCL.", {"left out the ½": "rho*V**2*S*CL", "did not square velocity": "rho*V*S*CL/2*(1*m/s)"}),
    Template("induced_drag", ("induced drag", "wing", "drag polar", "lifting line"), 2,
             "A wing with aspect ratio {AR} and Oswald efficiency {eff} operates at CL = {CL}. Find the induced drag coefficient.",
             {"AR": ([6, 8, 10, 12], ""), "eff": ([0.8, 0.85, 0.9], ""), "CL": ([0.4, 0.6, 0.8, 1.0], "")}, "CL**2/(pi*eff*AR)", "",
             ("It grows with the square of lift coefficient.",), "CDi = CL²/(πeAR).", {"did not square CL": "CL/(pi*eff*AR)", "left out π": "CL**2/(eff*AR)"}),
    Template("mach_temp", ("compressible", "isentropic", "stagnation", "mach"), 3,
             "Air (γ = 1.4) at static temperature {Tst} flows at Mach {M}. Find the stagnation temperature.",
             {"Tst": ([220, 250, 288, 300], "K"), "M": ([0.8, 1.5, 2, 2.5, 3], "")}, "Tst*(1+0.2*M**2)", "K",
             ("Use the adiabatic energy equation.", "(γ−1)/2 = 0.2 for air."), "T₀ = T[1 + (γ−1)M²/2].",
             {"used γ instead of (γ−1)/2": "Tst*(1+1.4*M**2)", "did not square Mach number": "Tst*(1+0.2*M)", "applied the pressure exponent to temperature": "Tst*(1+0.2*M**2)**3.5"}),
    Template("natural_freq", ("vibration", "natural frequency", "dynamics", "mass spring"), 2,
             "A mass of {m1} sits on a spring of stiffness {k}. Find the undamped natural frequency in hertz.",
             {"m1": ([1, 2, 4, 5, 10], "kg"), "k": ([500, 1000, 2000, 5000], "N/m")}, "sqrt(k/m1)/(2*pi)", "1/s",
             ("ωn = √(k/m) is in rad/s.", "Convert to cycles per second."), "f = (1/2π)√(k/m).", {"gave rad/s instead of Hz": "sqrt(k/m1)", "inverted stiffness and mass": "sqrt(m1/k)/(2*pi)/(1*s**2)"}),
    Template("damping_ratio", ("damping", "vibration", "second order", "control"), 3,
             "A system has mass {m1}, damping {c} and stiffness {k}. Find the damping ratio.",
             {"m1": ([1, 2, 4], "kg"), "c": ([5, 10, 20], "N*s/m"), "k": ([400, 900, 1600], "N/m")}, "c/(2*sqrt(k*m1))", "",
             ("Compare c with critical damping.",), "ζ = c/(2√(km)).", {"left out the factor of 2": "c/sqrt(k*m1)"}),
    Template("cfl", ("cfd", "courant", "stability", "numerical"), 2,
             "An explicit CFD scheme uses cell size {dx} with a maximum wave speed of {a}. For a Courant number of {C}, find the largest time step.",
             {"dx": ([1, 2, 5, 10], "mm"), "a": ([50, 100, 340, 500], "m/s"), "C": ([0.5, 0.8, 0.9, 1.0], "")}, "C*dx/a", "us",
             ("Information must not cross more than C cells in a step.",), "C = aΔt/Δx, so Δt = CΔx/a.", {"divided by the Courant number": "dx/(a*C)"}),
    Template("final_value", ("steady state error", "control", "feedback", "transfer function"), 3,
             "A unity-feedback loop has a type-0 plant with DC gain K = {K}. Find the steady-state error to a unit step.",
             {"K": ([4, 9, 19, 24, 49], "")}, "1/(1+K)", "", ("Use the final value theorem on E(s) = R(s)/(1+G(s)).",), "ess = 1/(1+K).",
             {"used 1/K": "1/K", "gave the output instead of the error": "K/(1+K)"}),
    Template("rl_time_constant", ("rl circuit", "time constant", "electronics", "circuit"), 2,
             "A resistor of {R} is in series with an inductor of {Lh}. Find the time constant.",
             {"R": ([10, 50, 100, 200], "ohm"), "Lh": ([5, 10, 20, 50], "mH")}, "Lh/R", "ms", ("Check units: henry per ohm.",), "τ = L/R.", {"inverted the ratio": "R/Lh*(1*s**2)"}),
]
TEMPLATES = {t.id: t for t in T}


def _show(value: float, unit: str) -> str:
    pretty = unit.replace("**2", "²").replace("**3", "³").replace("*", " ").replace("ohm", "Ω")
    number = f"{value:g}" if 1e-3 <= abs(value) < 1e6 or value == 0 else f"{value:.3g}"
    return f"{number} {pretty}".strip()


def instantiate(t: Template, rng: random.Random) -> dict:
    values = {k: rng.choice(c) for k, (c, _) in t.params.items()}
    q = {k: evaluate_units(f"{v!r}*({t.params[k][1]})" if t.params[k][1] else repr(v)) for k, v in values.items()}
    unit = evaluate_units(t.unit).units if t.unit else evaluate_units("1").units
    right = evaluate_units(t.answer, q).to(unit).magnitude
    traps = {}
    for name, expr in t.traps.items():
        wrong = evaluate_units(expr, q).to(unit).magnitude
        if abs(wrong - right) > 0.04 * abs(right):  # indistinguishable from correct for these numbers
            traps[name] = wrong
    return {"prompt": t.prompt.format(**{k: _show(v, t.params[k][1]) for k, v in values.items()}) + (f" Answer in {_show(1, t.unit)[2:]}." if t.unit else " It is dimensionless."),
            "answer": {"template": t.id, "value": right, "unit": t.unit, "tolerance": 0.02, "traps": traps, "method": t.method}}


def _store(db: Session, **f) -> Question:
    fp = hashlib.sha256(f"{f['module']}|{f['prompt']}".encode()).hexdigest()
    row = db.scalar(select(Question).where(Question.fingerprint == fp))
    if row is None:
        row = Question(fingerprint=fp, **f)
        db.add(row)
        db.flush()
    return row


_DEFINE = re.compile(r"(?:^|(?<=[.!?]\s))(?:The |An? )?([A-Z]?[A-Za-z][A-Za-z\- ]{3,45}?) (is|are|occurs when|refers to|is defined as|means) ([^.!?\n]{25,240})[.!?]")


def _cloze(chunk: str) -> list[tuple[str, str]]:
    out = []
    for m in _DEFINE.finditer(re.sub(r"\s+", " ", chunk)):
        term = m.group(1).strip()
        if len(term.split()) > 5 or term.split()[0].lower() in {"this", "it", "there", "these", "that", "which", "they", "we", "you", "each", "what", "if", "when"}:
            continue
        if detect_untrusted_instructions(m.group(0)):
            continue
        out.append((f"Fill in the term: “_____ {m.group(2)} {m.group(3)}.”", term))
    return out


def make_quiz(db: Session, *, topic: str, module: str | None = None, count: int = 5, seed: int | None = None) -> dict:
    rng, low = random.Random(seed), topic.casefold()
    states = [s for s in topic_states(db) if s["topic"].casefold() == low and (not module or s["module"].casefold() == module.casefold())]
    module = module or (states[0]["module"] if states else None)
    share = states[0]["accuracy"] if states and states[0]["scored_questions"] >= 3 else None
    level = 2 if share is None else 1 if share < 0.5 else 2 if share < 0.8 else 3
    hits = search_course(db, topic, module=module, limit=10)
    module = module or (hits[0]["module"] if hits and hits[0]["module"] else "General")
    words = set(re.findall(r"[a-z]{4,}", low))
    fits = [t for t in T if any(x in low or low in x for x in t.topics) or any(words & set(x.split()) for x in t.topics if len(words) == 1)]
    fits.sort(key=lambda t: (abs(t.difficulty - level), rng.random()))
    asked = {q for (q,) in db.execute(select(StudyAttempt.question_id).where(StudyAttempt.question_id.is_not(None)))}
    questions: list[Question] = []
    for i in range(max(1, count) if fits else 0):
        if len(questions) >= max(1, count - 2 if hits else count):
            break
        t = fits[i % len(fits)]
        made = instantiate(t, rng)
        q = _store(db, module=module, topic=topic, kind="numeric", prompt=made["prompt"], answer_json=json.dumps(made["answer"]),
                   hints_json=json.dumps(t.hints), difficulty=t.difficulty, origin="computed_template")
        if q not in questions:
            questions.append(q)
    for h in hits:
        if len(questions) >= count:
            break
        for prompt, term in _cloze(h["content"])[:2]:
            q = _store(db, module=module, topic=topic, kind="cloze", prompt=prompt, answer_json=json.dumps({"text": term}),
                       hints_json=json.dumps([f"It starts with “{term[0].upper()}” and has {len(term.split())} word(s)."]), difficulty=1,
                       source_chunk_id=h["chunk_id"], origin="course_source")
            if q.id not in asked and q not in questions and len(questions) < count:
                questions.append(q)
    for o in db.scalars(select(LearningObjective).order_by(LearningObjective.id)):
        if len(questions) >= count:
            break
        if low in f"{o.topic or ''} {o.objective}".casefold() and (not module or o.module == module):
            questions.append(_store(db, module=o.module, topic=topic, kind="explain", prompt=f"From memory: {o.objective}. Write or say your answer, then compare it with the source.",
                                    answer_json="{}", difficulty=3, objective_id=o.id, source_chunk_id=o.source_chunk_id, origin="course_source"))
    db.commit()
    return {"module": module, "topic": topic, "level": level, "questions": [public(db, q) for q in questions],
            "note": None if questions else "No template or source covers this topic yet. Import material on it first."}


def public(db: Session, q: Question) -> dict:
    return {"id": q.id, "kind": q.kind, "prompt": q.prompt, "difficulty": q.difficulty, "hints": len(json.loads(q.hints_json)), "origin": q.origin,
            "module": q.module, "topic": q.topic}


def _source(db: Session, q: Question) -> dict | None:
    chunk = db.get(CourseChunk, q.source_chunk_id) if q.source_chunk_id else None
    if not chunk:
        return None
    doc = db.get(CourseDocument, chunk.document_id)
    return {"document_id": doc.id, "title": doc.title, "page": chunk.page, "excerpt": chunk.content[:1200]}


def hint(q: Question, n: int) -> str | None:
    hints = json.loads(q.hints_json)
    return hints[n] if 0 <= n < len(hints) else None


def grade(db: Session, q: Question, answer: str, *, confidence: int | None = None, hints_used: int = 0, seconds: int | None = None,
          self_mark: bool | None = None) -> dict:
    key, correct, diagnosis, detail = json.loads(q.answer_json), None, None, None
    if q.kind == "numeric":
        expected = key["value"]
        try:
            given = evaluate_units(answer)
            bare = given.dimensionless
            if bare and key["unit"]:
                value = given.to("").magnitude  # the question named the unit
            else:
                value = given.to(evaluate_units(key["unit"]).units if key["unit"] else "").magnitude
        except Exception as exc:
            if isinstance(exc, MathError) or type(exc).__name__ == "DimensionalityError":
                if type(exc).__name__ == "DimensionalityError":
                    value, diagnosis = None, "answered in units of a different quantity"
                else:
                    raise MathError("I could not read that as a number. Try something like “12.5 kN m”.") from exc
            else:
                raise
        correct = value is not None and abs(value - expected) <= key["tolerance"] * abs(expected)
        if not correct and value is not None:
            diagnosis = next((n for n, w in key["traps"].items() if abs(value - w) <= key["tolerance"] * abs(w)), None)
            ratio = value / expected if expected else 0
            if diagnosis is None and ratio < 0:
                diagnosis = "sign error" if abs(ratio + 1) < 0.02 else None
            if diagnosis is None and ratio > 0:
                diagnosis = next((f"unit conversion out by 10^{p}" for p in (-9, -6, -3, -2, -1, 1, 2, 3, 6, 9) if abs(ratio / 10 ** p - 1) < 0.02), None)
        detail = {"expected": f"{expected:.4g} {_show(1, key['unit'])[2:] if key['unit'] else ''}".strip(), "method": key["method"]}
    elif q.kind == "cloze":
        a, b = (re.sub(r"[^a-z0-9 ]", "", re.sub(r"^(the|a|an) ", "", s.casefold().strip())) for s in (answer, key["text"]))
        correct = difflib.SequenceMatcher(None, a, b).ratio() >= 0.84
        detail = {"expected": key["text"]}
    elif self_mark is None:
        # Nothing here can judge free text reliably, so show the source and let the person decide.
        return {"graded": False, "needs_self_mark": True, "source": _source(db, q)}
    else:
        correct = self_mark
    a = record_attempt(db, module=q.module, topic=q.topic, correct_count=int(correct), total_count=1, confidence=confidence, difficulty=q.difficulty,
                       duration_seconds=seconds, hints_used=hints_used, error_type=diagnosis, question_id=q.id, source="quiz",
                       provenance_type=ProvenanceType.USER_ESTIMATE if q.kind == "explain" else ProvenanceType.OBSERVATION)
    if not correct:
        note_mistake(db, module=q.module, topic=q.topic, description=f"{q.prompt[:300]} — answered “{answer[:120]}”",
                     mistake_type=(diagnosis or "unclassified")[:80], correction=(detail or {}).get("expected"), attempt_id=a.id)
    state = next((s for s in topic_states(db) if s["module"] == q.module and s["topic"] == q.topic), None)
    return {"graded": True, "correct": bool(correct), "diagnosis": diagnosis, **(detail or {}), "source": _source(db, q), "state": state}
