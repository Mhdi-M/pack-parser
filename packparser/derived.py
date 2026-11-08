"""Safe derived-signal expressions.

A derived signal is a small arithmetic expression over named numeric values,
for example ``lead_distance_m / max(speed_mps, 0.1)``.  Expressions are parsed
with :mod:`ast` and validated before evaluation; no attribute access, subscript
or call to arbitrary code is allowed.

The module is deliberately independent of Qt and of asammdf so it can be used
by the CLI, the MCP server and the desktop app.
"""

from __future__ import annotations

import ast
import math
from dataclasses import dataclass, field

__all__ = [
    "DerivedError",
    "DerivedSignal",
    "BUILTINS",
    "evaluate",
    "evaluate_at",
    "derived_series",
    "describe",
]


class DerivedError(ValueError):
    """An expression could not be parsed, validated or evaluated."""


@dataclass(frozen=True)
class DerivedSignal:
    name: str
    expression: str
    unit: str = ""
    description: str = ""
    variables: dict[str, str] = field(default_factory=dict)


#: Named expressions shown in the UI and offered to the agent.  Each entry maps
#: the expression variables to the MF4 channels that carry them.
BUILTINS: dict[str, DerivedSignal] = {
    "speed_kph": DerivedSignal(
        "speed_kph",
        "speed_mps * 3.6",
        "km/h",
        "Ego speed in km/h",
        {"speed_mps": "sm_req_ego_motion.velocity.x.value"},
    ),
    "speed_mph": DerivedSignal(
        "speed_mph",
        "speed_mps * 2.2369362920544",
        "mph",
        "Ego speed in mph",
        {"speed_mps": "sm_req_ego_motion.velocity.x.value"},
    ),
    "accel_g": DerivedSignal(
        "accel_g",
        "accel_mps2 / 9.80665",
        "g",
        "Longitudinal acceleration in g",
        {"accel_mps2": "sm_req_ego_motion.acceleration.x.value"},
    ),
    "yaw_rate_deg_s": DerivedSignal(
        "yaw_rate_deg_s",
        "yaw_rate * 57.29577951308232",
        "deg/s",
        "Yaw rate in degrees per second",
        {"yaw_rate": "sm_req_ego_motion.angular_velocity.z.value"},
    ),
    "ttc_s": DerivedSignal(
        "ttc_s",
        "lead_distance_m / max(closing_speed_mps, 0.1)",
        "s",
        "Time to collision with the lead object",
        {
            "lead_distance_m": "fusion_pro_object_list.objects._0_.kinematic.dist_x.value",
            "closing_speed_mps": "sm_req_ego_motion.velocity.x.value",
        },
    ),
    "thw_s": DerivedSignal(
        "thw_s",
        "lead_distance_m / max(speed_mps, 0.1)",
        "s",
        "Time headway to the lead object",
        {
            "lead_distance_m": "fusion_pro_object_list.objects._0_.kinematic.dist_x.value",
            "speed_mps": "sm_req_ego_motion.velocity.x.value",
        },
    ),
}

#: Functions usable from expressions.
FUNCTIONS = {
    "abs": abs,
    "min": min,
    "max": max,
    "round": round,
    "sqrt": math.sqrt,
    "exp": math.exp,
    "log": math.log,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "atan2": math.atan2,
    "floor": math.floor,
    "ceil": math.ceil,
    "clamp": lambda value, low, high: max(low, min(high, value)),
    "where": lambda condition, when_true, when_false: when_true if condition else when_false,
}

CONSTANTS = {"pi": math.pi, "e": math.e}

_ALLOWED_NODES = (
    ast.Expression,
    ast.BinOp,
    ast.UnaryOp,
    ast.Constant,
    ast.Name,
    ast.Load,
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Div,
    ast.Pow,
    ast.Mod,
    ast.USub,
    ast.UAdd,
    ast.Call,
    ast.Compare,
    ast.Lt,
    ast.LtE,
    ast.Gt,
    ast.GtE,
    ast.Eq,
    ast.NotEq,
    ast.BoolOp,
    ast.And,
    ast.Or,
    ast.IfExp,
)


def _validate(tree: ast.AST) -> None:
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED_NODES):
            raise DerivedError(
                f"expression uses unsupported syntax: {type(node).__name__}"
            )
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in FUNCTIONS:
                raise DerivedError("only the built-in math helpers may be called")
            if node.keywords:
                raise DerivedError("keyword arguments are not supported")
        if isinstance(node, ast.Name) and node.id.startswith("__"):
            raise DerivedError("private names are not allowed")


def compile_expression(expression: str):
    """Validate ``expression`` and return a compiled code object."""
    if not str(expression or "").strip():
        raise DerivedError("expression is empty")
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError as exc:
        raise DerivedError(f"syntax error: {exc.msg}") from exc
    _validate(tree)
    return compile(tree, "<derived>", "eval")


def describe(expression: str) -> str:
    """Return a short human-readable description of an expression."""
    return " ".join(str(expression).split())


def evaluate(expression: str, env: dict, *, strict: bool = True):
    """Evaluate an expression against ``env``.

    Missing names are an error when ``strict`` is true (the default); otherwise
    the result is ``None``.  Non-numeric values are treated as missing.
    """
    code = compile_expression(expression)
    scope = dict(CONSTANTS)
    scope.update(FUNCTIONS)
    for key, value in (env or {}).items():
        try:
            if value is None:
                continue
            number = float(value)
            if math.isfinite(number):
                scope[str(key)] = number
        except (TypeError, ValueError):
            continue
    try:
        result = eval(code, {"__builtins__": {}}, scope)  # noqa: S307 - validated AST
    except NameError as exc:
        if strict:
            raise DerivedError(str(exc)) from exc
        return None
    except (ValueError, ZeroDivisionError, OverflowError, TypeError) as exc:
        if strict:
            raise DerivedError(str(exc)) from exc
        return None
    if isinstance(result, bool):
        return int(result)
    try:
        number = float(result)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _numeric(ts, samples):
    """Return ``[(t, value)]`` for the finite numeric samples."""
    out: list[tuple[float, float]] = []
    if ts is None or samples is None:
        return out
    for stamp, value in zip(ts, samples):
        try:
            stamp = float(stamp)
            number = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(stamp) and math.isfinite(number):
            out.append((stamp, number))
    return out


def _resample(pairs: list[tuple[float, float]], grid):
    """Nearest-neighbour resampling; ``grid`` is a list of seconds."""
    if not pairs:
        return [None] * len(grid)
    import bisect

    times = [p[0] for p in pairs]
    out: list[float | None] = []
    for t in grid:
        i = bisect.bisect_left(times, t)
        if i <= 0:
            index = 0
        elif i >= len(times):
            index = len(times) - 1
        else:
            index = i - 1 if abs(times[i - 1] - t) <= abs(times[i] - t) else i
        value = pairs[index][1]
        # Do not invent values far outside the signal's own range.
        if abs(times[index] - t) > 5.0:
            out.append(None)
        else:
            out.append(value)
    return out


def _grid(start: float, end: float, step: float) -> list[float]:
    step = max(0.001, float(step))
    start = float(start)
    end = float(end)
    if end <= start:
        return [start]
    count = int(math.floor((end - start) / step))
    grid = [start + i * step for i in range(count + 1)]
    if not grid or grid[-1] < end - 1e-9:
        grid.append(end)
    return grid


def evaluate_at(mf4, expression: str, variables: dict[str, str] | None = None,
                t: float | None = None):
    """Evaluate one expression at an MF4 time.

    ``variables`` maps expression names to MF4 channel names.  If it is omitted
    the built-in definition whose expression matches is used.
    """
    if t is None:
        raise DerivedError("a time is required")
    mapping = dict(variables or {})
    if not mapping:
        for definition in BUILTINS.values():
            if definition.expression == expression or definition.name == expression:
                mapping = dict(definition.variables)
                expression = definition.expression
                break
    env: dict[str, float] = {}
    for name, channel in mapping.items():
        value = mf4.value_at(channel, float(t))
        if value is not None:
            env[name] = float(value)
    return evaluate(expression, env, strict=False)


def derived_series(
    mf4,
    expression: str,
    variables: dict[str, str] | None = None,
    start: float = 0.0,
    end: float | None = None,
    step: float = 0.05,
    limit: int = 5000,
) -> dict:
    """Compute an expression over a resampled MF4 time grid.

    Returns ``{"name", "unit", "expression", "t": [...], "v": [...]}``.  The
    expression is evaluated with ``strict=False`` so gaps simply produce
    ``None`` values instead of aborting the whole series.
    """
    if end is None:
        end = float(mf4.duration())
    grid = _grid(start, end, step)
    if len(grid) > max(1, int(limit)):
        stride = int(math.ceil(len(grid) / max(1, int(limit))))
        grid = grid[::stride]
    mapping = dict(variables or {})
    unit = ""
    name = describe(expression)
    if not mapping:
        for definition in BUILTINS.values():
            if definition.expression == expression or definition.name == expression:
                mapping = dict(definition.variables)
                unit = definition.unit
                name = definition.name
                expression = definition.expression
                break
    if not mapping:
        raise DerivedError(
            "give a variables mapping (expression name -> MF4 channel) for this expression"
        )
    columns: dict[str, list] = {}
    for variable, channel in mapping.items():
        ts, samples = mf4.signal(channel)
        if ts is None:
            raise DerivedError(f"MF4 signal not found: {channel}")
        columns[variable] = _resample(_numeric(ts, samples), grid)
    times: list[float] = []
    values: list[float | None] = []
    for index, t in enumerate(grid):
        env = {
            variable: column[index]
            for variable, column in columns.items()
            if column[index] is not None
        }
        value = evaluate(expression, env, strict=False)
        if value is None and not env:
            continue
        times.append(round(t, 4))
        values.append(None if value is None else round(value, 6))
    return {
        "name": name,
        "unit": unit,
        "expression": expression,
        "variables": mapping,
        "t": times,
        "v": values,
        "samples": len(values),
    }
