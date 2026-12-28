"""Deterministic grade arithmetic. University rules are inputs, never assumptions."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..academic_models import Assessment
from ..os_models import AcademicModule
from .academic import assessment_conflicts
from .prefs import load


def module_grade(assessments: list[Assessment], target: float | None = None) -> dict:
    weighted = [a for a in assessments if a.weight_percent is not None]
    total = sum(a.weight_percent for a in weighted)
    marked = [a for a in weighted if a.score_percent is not None]
    earned = sum(a.weight_percent * a.score_percent / 100 for a in marked)
    done = sum(a.weight_percent for a in marked)
    left = max(0.0, 100 - done)
    warnings = []
    if weighted and abs(total - 100) > 0.01:
        warnings.append(f"Recorded weightings add up to {total:g}%, not 100%." + (" The rest is treated as unmarked." if total < 100 else " Check for duplicates before trusting these figures."))
    if any(a.weight_percent is None for a in assessments):
        warnings.append("Some assessments have no weighting and are left out.")
    needed = None
    if target is not None and total <= 100.01:
        needed = {"target": target, "average_needed_on_rest": round((target - earned) / left * 100, 1) if left > 0 else None}
        needed["possible"] = (earned >= target) if left <= 0 else needed["average_needed_on_rest"] <= 100
        if left > 0 and needed["average_needed_on_rest"] < 0:
            needed["average_needed_on_rest"] = 0.0
    hurdles = [{"title": a.title, "hurdle": a.hurdle_percent, "score": a.score_percent,
                "met": None if a.score_percent is None else a.score_percent >= a.hurdle_percent}
               for a in assessments if a.hurdle_percent is not None]
    return {
        "marked_weight": round(done, 2), "average_so_far": round(earned / done * 100, 2) if done else None,
        "worst_case": round(earned, 2), "best_case": round(earned + left, 2) if total <= 100.01 else None,
        "final": round(earned, 2) if left <= 0.01 and total <= 100.01 else None, "needed": needed, "hurdles": hurdles, "warnings": warnings,
    }


def overview(db: Session, targets: dict[str, float] | None = None) -> dict:
    prefs = load(db)
    modules = {m.name: m for m in db.scalars(select(AcademicModule))}
    by_module: dict[str, list[Assessment]] = {n: [] for n in modules}
    for a in db.scalars(select(Assessment).order_by(Assessment.deadline)):
        by_module.setdefault(a.module, []).append(a)
    rows = []
    for name, items in sorted(by_module.items()):
        m = modules.get(name)
        target = (targets or {}).get(name, m.target_mark if m else None)
        rows.append({"module": name, "credits": m.credits if m else None, "study_year": m.study_year if m else None,
                     **module_grade(items, target),
                     "assessments": [{"id": a.id, "title": a.title, "weight_percent": a.weight_percent, "score_percent": a.score_percent,
                                      "deadline": a.deadline, "conflicts": assessment_conflicts(a)} for a in items]})
    years = {}
    for y in sorted({r["study_year"] for r in rows if r["study_year"] is not None}):
        mods = [r for r in rows if r["study_year"] == y]
        known = [r for r in mods if r["credits"]]
        graded = [r for r in known if r["average_so_far"] is not None]
        credits = sum(r["credits"] for r in known)
        ok = credits and all(r["best_case"] is not None for r in known)
        years[str(y)] = {
            "credits": credits,
            "average_so_far": round(sum(r["credits"] * r["average_so_far"] for r in graded) / sum(r["credits"] for r in graded), 2) if graded else None,
            "based_on_credits": sum(r["credits"] for r in graded),
            "worst_case": round(sum(r["credits"] * r["worst_case"] for r in known) / credits, 2) if ok else None,
            "best_case": round(sum(r["credits"] * r["best_case"] for r in known) / credits, 2) if ok else None,
            "missing_credits": [r["module"] for r in mods if not r["credits"]],
        }
    degree = {"available": False, "reason": "Enter your year weightings and classification boundaries in Settings. They differ by programme, so none are assumed."}
    if prefs.study_year_weights and prefs.classification_bands:
        w = prefs.study_year_weights
        missing = [y for y, v in w.items() if v > 0 and years.get(y, {}).get("worst_case") is None]
        lo = hi = 0.0
        for y, v in w.items():
            yr = years.get(y, {})
            lo += v * (yr.get("worst_case") or 0)
            hi += v * (yr.get("best_case") if yr.get("best_case") is not None else 100)
        total = sum(w.values())
        bands = sorted(prefs.classification_bands, key=lambda b: -b.minimum)

        def name_of(x):
            return next((b.name for b in bands if x >= b.minimum), "below the lowest boundary entered")
        if total > 0:
            degree = {"available": True, "worst_case": round(lo / total, 2), "best_case": round(hi / total, 2), "worst_band": name_of(lo / total),
                      "best_band": name_of(hi / total), "years_without_marks": missing,
                      "note": "Arithmetic on the rules you entered. Rounding, borderline and resit rules are not modelled."}
    return {"modules": rows, "years": years, "degree": degree}
