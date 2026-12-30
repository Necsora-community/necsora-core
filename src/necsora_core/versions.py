"""Version ranges of module dependencies, as in ``component.yaml``: ``1.2.3``, ``^1.2``,
``~0.3.1``, ``>=1.0.0 <2.0.0``. Same rules as ``necsora_core.conventions``."""

import re

_CLAUSE = re.compile(
    r"^(\^|~|>=|<=|>|<|=)?((?:0|[1-9]\d*)(?:\.(?:0|[1-9]\d*)){0,2})(?:-[0-9A-Za-z.-]+)?$"
)


def is_valid_range(spec: str) -> bool:
    clauses = spec.split()
    return bool(clauses) and all(_CLAUSE.match(clause) for clause in clauses)


def _parse(text: str) -> tuple[int, int, int]:
    parts = [int(p) for p in re.split(r"[-+]", text.strip(), maxsplit=1)[0].split(".")]
    return tuple([*parts, 0, 0, 0][:3])  # type: ignore[return-value]


def satisfies(version: str, spec: str) -> bool:
    """Whether ``version`` is in the range. Raises ``ValueError`` for a malformed range."""
    if not is_valid_range(spec):
        raise ValueError(f"invalid version range: {spec!r}")
    v = _parse(version)
    for clause in spec.split():
        operator, base = _CLAUSE.match(clause).groups()
        low, given = _parse(base), len(base.split("."))
        major, minor, patch = low
        if operator == "^":
            if major > 0 or given == 1:
                upper = (major + 1, 0, 0)
            elif minor > 0 or given == 2:
                upper = (0, minor + 1, 0)
            else:
                upper = (0, 0, patch + 1)
            ok = low <= v < upper
        elif operator == "~":
            ok = low <= v < ((major, minor + 1, 0) if given > 1 else (major + 1, 0, 0))
        elif operator == ">=":
            ok = v >= low
        elif operator == "<=":
            ok = v <= low
        elif operator == ">":
            ok = v > low
        elif operator == "<":
            ok = v < low
        else:
            ok = v == low
        if not ok:
            return False
    return True
