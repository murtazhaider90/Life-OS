"""A small expression language for engineering maths.

SymPy's and Pint's own string parsers are not safe on untrusted text (SymPy's uses eval).
Expressions are parsed with `ast` here and only whitelisted nodes and names are built.
"""
from __future__ import annotations

import ast
import re

FUNCTIONS = {"sin", "cos", "tan", "asin", "acos", "atan", "atan2", "sinh", "cosh", "tanh", "exp", "log", "log10", "sqrt", "abs"}
CONSTANTS = {"pi", "e"}
MAX_LENGTH = 600
_OPS = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b, ast.Div: lambda a, b: a / b}


class MathError(ValueError):
    pass


def normalise(text: str) -> str:
    text = text.strip().replace("^", "**").replace("×", "*").replace("·", "*").replace("−", "-").replace("²", "**2").replace("³", "**3")
    text = re.sub(r"(?<=[\d)])\s+(?=[A-Za-z(])", "*", text)          # 5 kN -> 5*kN
    text = re.sub(r"(?<![A-Za-z_\d.])(\d+(?:\.\d+)?)(?=[A-Za-df-z_(])", r"\1*", text)  # 3x -> 3*x, but keep 1e5
    text = re.sub(r"(?<=[A-Za-z\d])\s+(?=[A-Za-z])", "*", text)       # kN m -> kN*m
    return text


def build(text: str, name, function, number, power):
    """Walk an expression, delegating leaves to the caller's algebra (SymPy or Pint)."""
    if len(text) > MAX_LENGTH:
        raise MathError("that expression is too long")
    try:
        tree = ast.parse(normalise(text), mode="eval")
    except (SyntaxError, ValueError, RecursionError) as exc:
        raise MathError(f"could not read “{text[:80]}” as an expression") from exc

    def walk(n):
        if isinstance(n, ast.Expression):
            return walk(n.body)
        if isinstance(n, ast.Constant) and type(n.value) in (int, float):
            if abs(n.value) > 1e100:
                raise MathError("number too large")
            return number(n.value)
        if isinstance(n, ast.Name):
            return name(n.id)
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.UAdd)):
            v = walk(n.operand)
            return -v if isinstance(n.op, ast.USub) else v
        if isinstance(n, ast.BinOp):
            if isinstance(n.op, ast.Pow):
                return power(walk(n.left), walk(n.right))
            if type(n.op) in _OPS:
                return _OPS[type(n.op)](walk(n.left), walk(n.right))
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in FUNCTIONS and not n.keywords:
            return function(n.func.id, [walk(a) for a in n.args])
        raise MathError("only arithmetic, named variables and standard functions are allowed")

    try:
        return walk(tree)
    except ZeroDivisionError as exc:
        raise MathError("division by zero") from exc
    except RecursionError as exc:
        raise MathError("that expression is nested too deeply") from exc


def to_sympy(text: str):
    import sympy as sp

    def power(a, b):
        if b.is_number and abs(float(b)) > 200:
            raise MathError("exponent too large")
        return a ** b

    names = {"abs": "Abs", "log10": None}

    def fn(f, args):
        if f == "log10":
            return sp.log(*args) / sp.log(10)
        return getattr(sp, names.get(f, f))(*args)

    def name(x):
        if len(x) > 30 or x.startswith("_"):
            raise MathError("invalid variable name")
        return {"pi": sp.pi, "e": sp.E}.get(x, sp.Symbol(x, real=True))

    return build(text, name, fn, lambda v: sp.nsimplify(str(v)) if isinstance(v, float) else sp.Integer(v), power)


_ureg = None


def ureg():
    global _ureg
    if _ureg is None:
        import pint

        _ureg = pint.UnitRegistry(autoconvert_offset_to_baseunit=True)
    return _ureg


def _pint_power(a, b):
    exponent = b.to("").magnitude if hasattr(b, "to") else b
    if abs(exponent) > 200:
        raise MathError("exponent too large")
    return a ** exponent


def evaluate_units(text: str, variables: dict | None = None):
    """Evaluate with units. Unknown names are looked up as units."""
    import math

    import pint

    u, variables = ureg(), variables or {}

    def name(x):
        if x in variables:
            return variables[x]
        if x in CONSTANTS:
            return u.Quantity(getattr(math, x))
        if not re.fullmatch(r"[A-Za-zµΩ_]{1,30}", x) or x.startswith("_"):
            raise MathError("invalid name")
        try:
            return u.Quantity(1, u.parse_units(x))
        except Exception as exc:
            raise MathError(f"“{x}” is neither a variable you defined nor a known unit") from exc

    def fn(f, args):
        if f == "sqrt":
            return args[0] ** 0.5
        if f == "abs":
            return abs(args[0])
        if f == "atan2":
            return u.Quantity(math.atan2(args[0].to_base_units().magnitude, args[1].to_base_units().magnitude))
        return u.Quantity(getattr(math, f)(args[0].to("").magnitude))

    try:
        out = build(text, name, fn, u.Quantity, _pint_power)
        return out if hasattr(out, "units") else u.Quantity(out)
    except pint.DimensionalityError as exc:
        raise MathError(f"units do not match: {exc}") from exc
    except (OverflowError, ValueError, TypeError) as exc:
        if isinstance(exc, MathError):
            raise
        raise MathError(str(exc)) from exc
