"""Runs one maths request from stdin and exits. The parent enforces the time limit."""
from __future__ import annotations

import json
import sys

from app.services.mathexpr import MathError, evaluate_units, to_sympy


def _split(eq: str) -> tuple[str, str]:
    sides = eq.replace("==", "=").split("=")
    if len(sides) != 2:
        raise MathError("write one equation with a single =")
    return sides[0], sides[1]


def op_evaluate(r):
    variables = {k: evaluate_units(str(v)) for k, v in (r.get("variables") or {}).items()}
    q = evaluate_units(r["expression"], variables)
    if r.get("unit"):
        q = q.to(evaluate_units(r["unit"]).units)
    else:
        q = q.to_compact() if not q.dimensionless else q.to("")
    return {"value": float(q.magnitude), "unit": f"{q.units:~P}", "text": f"{q.magnitude:.6g} {q.units:~P}".strip(), "exact": False}


def op_dimensions(r):
    variables = {k: evaluate_units(str(v)) for k, v in (r.get("variables") or {}).items()}
    a, b = (evaluate_units(s, variables) for s in _split(r["equation"]))
    ok = a.dimensionality == b.dimensionality
    return {"consistent": ok, "left": str(a.dimensionality), "right": str(b.dimensionality),
            "text": "Dimensions agree." if ok else f"Dimensions differ: {a.dimensionality} on the left, {b.dimensionality} on the right."}


def _sym(expr):
    import sympy as sp

    return {"text": str(expr), "latex": sp.latex(expr), "exact": not expr.has(sp.Float)}


def op_simplify(r):
    import sympy as sp

    return _sym(sp.simplify(to_sympy(r["expression"])))


def op_differentiate(r):
    import sympy as sp

    return _sym(sp.simplify(sp.diff(to_sympy(r["expression"]), sp.Symbol(r["variable"], real=True), min(int(r.get("order", 1)), 6))))


def op_integrate(r):
    import sympy as sp

    x, f = sp.Symbol(r["variable"], real=True), to_sympy(r["expression"])
    if r.get("lower") is not None and r.get("upper") is not None:
        lims = (x, to_sympy(str(r["lower"])), to_sympy(str(r["upper"])))
        out = sp.integrate(f, lims)
        if out.has(sp.Integral):
            v = sp.N(out)
            return {**_sym(v), "exact": False, "method": "numerical quadrature"}
        return _sym(sp.simplify(out))
    out = sp.integrate(f, x)
    if out.has(sp.Integral):
        raise MathError("no closed form was found; give limits for a numerical answer")
    return {**_sym(out), "checked": sp.simplify(sp.diff(out, x) - f) == 0}


def op_solve(r):
    import sympy as sp

    eqs = r["equations"][:6]
    exprs = [to_sympy(a) - to_sympy(b) for a, b in map(_split, eqs)]
    unknowns = [sp.Symbol(v, real=True) for v in r["variables"][:6]]
    sols = sp.solve(exprs, unknowns, dict=True)
    if not sols:
        raise MathError("no real solution was found")
    # Substitute back: a solver's answer is only reported if it satisfies the equations.
    good = [s for s in sols if all(sp.simplify(e.subs(s)) == 0 or abs(sp.N(e.subs(s), 20)) < 1e-9 for e in exprs)]
    return {"solutions": [{str(k): _sym(v) for k, v in s.items()} for s in good], "checked": len(good) == len(sols),
            "text": "; ".join(", ".join(f"{k} = {v}" for k, v in s.items()) for s in good)}


def op_equivalent(r):
    """Is each line of working algebraically equal to the one before?"""
    import random

    import sympy as sp

    lines = [x for x in r["steps"] if x.strip()][:20]
    if len(lines) < 2:
        raise MathError("give at least two lines of working")
    exprs = [to_sympy(x) for x in lines]
    out, rng = [], random.Random(3)
    for i, (a, b) in enumerate(zip(exprs, exprs[1:])):
        diff = sp.simplify(a - b)
        same = diff == 0
        example = None
        if not same:
            free, tested, equal = sorted(diff.free_symbols, key=str), 0, True
            for _ in range(12):
                point = {s: sp.Rational(rng.randint(3, 60), 7) for s in free}
                x, y = sp.N(a.subs(point)), sp.N(b.subs(point))
                if not (x.is_real and y.is_real):
                    continue
                tested += 1
                if abs(x - y) > 1e-9 * (1 + abs(x)):
                    equal, example = False, {"at": {str(k): str(v) for k, v in point.items()}, "before": f"{x:.6g}", "after": f"{y:.6g}"}
                    break
            same = equal and tested >= 3
        out.append({"from": lines[i], "to": lines[i + 1], "equal": bool(same), "counterexample": example})
    wrong = next((s for s in out if not s["equal"]), None)
    return {"steps": out, "text": "Every step holds." if not wrong else f"The step to “{wrong['to']}” changes the value."}


def op_matrix(r):
    import sympy as sp

    rows = r["matrix"]
    if not rows or len(rows) > 12 or any(len(x) != len(rows[0]) or len(x) > 12 for x in rows):
        raise MathError("give a rectangular matrix no larger than 12×12")
    m, what = sp.Matrix([[to_sympy(str(c)) for c in x] for x in rows]), r.get("operation", "det")
    if what == "det":
        return _sym(sp.simplify(m.det()))
    if what == "inverse":
        if m.det() == 0:
            raise MathError("the matrix is singular")
        return _sym(m.inv())
    if what == "eigenvalues":
        return {"text": ", ".join(f"{k} (×{n})" if n > 1 else str(k) for k, n in m.eigenvals().items()), "exact": True}
    if what == "solve":
        b = sp.Matrix([to_sympy(str(c)) for c in r["rhs"]])
        x = m.LUsolve(b)
        return {**_sym(x), "checked": sp.simplify(m * x - b) == sp.zeros(*b.shape)}
    raise MathError("operation must be det, inverse, eigenvalues or solve")


def op_ode(r):
    """Fixed-step RK4 for a first-order system, with a half-step run as an error estimate."""
    import sympy as sp

    states, t = list(r["states"])[:8], sp.Symbol("t", real=True)
    symbols = [sp.Symbol(s, real=True) for s in states]
    f = sp.lambdify([t, *symbols], [to_sympy(r["states"][s]["rate"]) for s in states], "math")
    y0, t0, t1 = [float(r["states"][s]["initial"]) for s in states], float(r.get("start", 0)), float(r["end"])

    def run(n):
        h, y, pts = (t1 - t0) / n, list(y0), [[t0, *y0]]
        for i in range(n):
            x = t0 + i * h
            k1 = f(x, *y)
            k2 = f(x + h / 2, *[a + h / 2 * b for a, b in zip(y, k1)])
            k3 = f(x + h / 2, *[a + h / 2 * b for a, b in zip(y, k2)])
            k4 = f(x + h, *[a + h * b for a, b in zip(y, k3)])
            y = [a + h / 6 * (p + 2 * q + 2 * s + u) for a, p, q, s, u in zip(y, k1, k2, k3, k4)]
            pts.append([x + h, *y])
        return pts

    n = min(max(int(r.get("steps", 400)), 20), 5000)
    coarse, fine = run(n), run(2 * n)
    err = max(abs(a - b) for a, b in zip(coarse[-1][1:], fine[-1][1:]))
    stride = max(1, len(fine) // 200)
    return {"columns": ["t", *states], "points": fine[::stride] + ([fine[-1]] if (len(fine) - 1) % stride else []), "error_estimate": err, "exact": False,
            "text": ", ".join(f"{s}({t1:g}) = {v:.6g}" for s, v in zip(states, fine[-1][1:])) + f" (step-halving difference {err:.1e})"}


OPS = {k[3:]: v for k, v in list(globals().items()) if k.startswith("op_")}


def main() -> int:
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (1500 * 2 ** 20,) * 2)
    except (ImportError, ValueError, OSError):
        pass  # Windows: the parent's time limit still applies
    req = json.loads(sys.stdin.read())
    try:
        out = {"ok": True, **OPS[req["op"]](req)}
    except MathError as exc:
        out = {"ok": False, "error": str(exc)}
    except KeyError as exc:
        out = {"ok": False, "error": f"missing or unknown field {exc}"}
    except Exception as exc:
        out = {"ok": False, "error": f"that could not be computed ({type(exc).__name__}: {str(exc)[:160]})"}
    print(json.dumps(out, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
