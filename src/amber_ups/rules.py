"""Deterministic requirement comparison. No model output is trusted for the decision itself.

Semantics (see docs/ARCHITECTURE.md):
- kW and kVA are never equated; a unit mismatch is "missing" + review, not a guess.
- Absence of evidence is "missing", never "complies".
- An explicit exclusion of required scope is "deviates".
- Disagreeing offer facts are "conflicting".
"""

from decimal import Decimal, InvalidOperation

from .schemas import OfferFact, Requirement, Status

UNITS = {"kw": "kW", "kva": "kVA", "v": "V", "vac": "V", "week": "weeks", "weeks": "weeks", "wk": "weeks"}

# ponytail: fixed-score policy v1; replace with calibrated scores once eval data exists.
CONFIDENCE_POLICY = "v1"
REVIEW_THRESHOLD = 0.7


def unit(u: str | None) -> str | None:
    return UNITS.get(u.strip().casefold(), u.strip()) if u else None


def _num(v: str) -> Decimal | None:
    try:
        return Decimal(v.replace(",", ""))
    except InvalidOperation:
        return None


def _same(a: OfferFact, b: OfferFact) -> bool:
    if (x := _num(a.value)) is not None and (y := _num(b.value)) is not None:
        return x == y and unit(a.unit) == unit(b.unit)
    return a.value.replace(" ", "").casefold() == b.value.replace(" ", "").casefold()


def compare(req: Requirement, facts: list[OfferFact]) -> tuple[Status, str, OfferFact | None, float]:
    """Returns (status, rationale, decisive fact, confidence)."""
    if req.operator in ("ge", "le", "eq") and req.unit:
        usable = [f for f in facts if unit(f.unit) == unit(req.unit)]
        other = sorted({unit(f.unit) for f in facts if unit(f.unit) != unit(req.unit)} - {None})
        if not usable:
            why = f"no offered value in {unit(req.unit)}"
            if other:
                why += f"; offer states {', '.join(other)}, which is not converted without explicit evidence"
            return "missing", why, None, 0.4 if other else 0.5
        facts = usable

    if not facts:
        return "missing", "offer documents contain no statement for this requirement", None, 0.5
    if any(not _same(facts[0], f) for f in facts[1:]):
        vals = ", ".join(sorted({f"{f.value} {f.unit or ''}".strip() for f in facts}))
        return "conflicting", f"offer documents disagree: {vals}", facts[0], 0.3

    f = facts[0]
    if req.operator == "included":
        ok = f.value.casefold() == "included"
        return ("complies" if ok else "deviates"), f"{req.item or 'scope'} is {f.value.casefold()} in the offer", f, 0.9

    if req.operator == "eq" and req.field == "identity":
        ok = _same(f, OfferFact(field=req.field, value=req.expected_value, sources=[]))
        return ("complies" if ok else "deviates"), f"offered {f.value}, required {req.expected_value}", f, 0.9

    got, want = _num(f.value), _num(req.expected_value)
    if got is None or want is None:
        ok = f.value.casefold() == req.expected_value.casefold()
    else:
        ok = {"eq": got == want, "ge": got >= want, "le": got <= want}[req.operator]
    sym = {"eq": "=", "ge": ">=", "le": "<="}[req.operator]
    u = f" {unit(req.unit)}" if req.unit else ""
    return ("complies" if ok else "deviates"), f"offered {f.value}{u}, required {sym} {req.expected_value}{u}", f, 0.9
