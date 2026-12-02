"""level_bids: line bids up on the required scope, using prior compliance results.

All arithmetic is Decimal. Nothing is estimated or converted: if required scope has no verified
price, or currency/tax basis is mixed or unstated, comparable_total stays null.
"""

import re
import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

from . import evidence
from .backends.base import Backend, get_backend
from .backends.heuristic import SCOPE_ITEMS
from .documents import load_pdf
from .schemas import (BidComparison, ComplianceResult, CostLine, Document, ExtractedCost, LevelingResult, Run,
                      SourceRef)


class StaleEvidence(ValueError):
    """Compliance results do not match the documents being leveled."""


def _dec(s: str) -> Decimal | None:
    try:
        d = Decimal(s.replace(",", ""))
    except InvalidOperation:
        return None
    return d if d.is_finite() and d >= 0 else None


QUANTITY = re.compile(r"(?<![\d.,])(\d+)\s*(?:x|×|nos?\b|units?\b|off\b)", re.I)


def _verify_cost(c: ExtractedCost, doc: Document) -> SourceRef:
    """Quote on page, price written next to its currency, quantity matching the one the line states."""
    ref = evidence.verify(SourceRef(document_id=doc.document_id, page=c.page, quote=c.quote), {doc.document_id: doc})
    if not ref.verified:
        return ref

    def fail(why: str) -> SourceRef:
        return ref.model_copy(update={"verified": False, "problem": why})

    price, qty = _dec(c.unit_price), _dec(c.quantity)
    if price is None or qty is None:
        return fail("unparseable number")
    cur, num = re.escape(c.currency), r"\d[\d,]*(?:\.\d+)?"
    priced = re.findall(rf"{cur}\s*({num})|({num})\s*{cur}", c.quote, re.I)
    if price not in [_dec((a or b).rstrip(",")) for a, b in priced]:
        return fail(f"price {c.unit_price} {c.currency} not written together in quote")
    stated = [Decimal(q) for q in QUANTITY.findall(c.quote)]
    if (stated and qty not in stated) or (not stated and qty != 1):
        return fail(f"quantity {c.quantity} does not match quote")
    return ref


def _compare_bid(doc: Document, comp: ComplianceResult, raw: list[ExtractedCost], errors: list[str]) -> BidComparison:
    lines: list[CostLine] = []
    totals: list[ExtractedCost] = []
    problems: list[str] = []  # anything here blocks comparable_total
    asks: list[str] = []

    for c in raw:
        ref = _verify_cost(c, doc)
        qty, price = _dec(c.quantity), _dec(c.unit_price)
        if not ref.verified:
            errors.append(f"rejected price ({ref.problem}): {c.scope_id} p{c.page} {doc.filename}")
            problems.append(f"a {c.scope_id} price failed verification")
            continue
        if c.kind == "total":
            totals.append(c)
            continue
        # An unambiguous optional line label identifies both the service and its pricing status.
        label, sep, _ = c.quote.partition(":")
        if sep and re.fullmatch(r"optional\s+[\w -]+", label.strip(), re.I):
            scopes = [scope for scope, pattern in SCOPE_ITEMS.items() if pattern.search(label)]
            if len(scopes) == 1:
                c = c.model_copy(update={"scope_id": scopes[0], "optional": True})
        lines.append(CostLine(scope_id=c.scope_id, quantity=c.quantity, unit_price=str(price), amount=str(qty * price),
                              currency=c.currency.upper(), tax_basis=c.tax_basis,
                              inclusion_status="optional" if c.optional else "included", evidence=ref))

    base = [l for l in lines if l.inclusion_status == "included"]
    subtotal = sum((Decimal(l.amount) for l in base), Decimal(0)) if base else None
    if not any(l.scope_id == "equipment" for l in base):
        problems.append("equipment: no priced UPS line")
    for s in sorted({l.scope_id for l in base if [x.scope_id for x in base].count(l.scope_id) > 1 and l.scope_id != "other"}):
        problems.append(f"{s}: priced more than once; possible double count")

    # Required scope: every spec "included" requirement must be covered or separately priced.
    options: list[CostLine] = []
    unresolved: list[str] = []
    for f in comp.findings:
        if f.field != "scope":
            continue
        priced_base = any(l.scope_id == f.item for l in base)
        priced_opt = [l for l in lines if l.scope_id == f.item and l.inclusion_status == "optional"]
        if f.status == "complies":  # stated as supplied; cost sits in a base line
            if priced_opt and not priced_base:
                problems.append(f"{f.item}: stated as included but priced only as an option")
            continue
        if f.status == "missing" and priced_base:
            continue  # priced in the base offer; still listed under eligibility_reasons
        if f.status == "deviates" and len(priced_opt) == 1 and not priced_base:
            options.append(priced_opt[0])
            asks.append(f"Confirm the optional {f.item} price ({priced_opt[0].currency} {priced_opt[0].amount}) "
                        "will be part of the awarded scope.")
            continue
        unresolved.append(f.item)
        asks.append({"deviates": f"{f.item}: offer excludes it. Provide a price to include it, or confirm who supplies it.",
                     "missing": f"{f.item}: offer does not state whether it is included. Confirm and price it.",
                     "conflicting": f"{f.item}: offer documents contradict each other. State which applies."}[f.status])
    problems += [f"{s}: required scope is unresolved" for s in unresolved]

    used = base + options
    currencies, taxes = {l.currency for l in used}, {l.tax_basis for l in used}
    if len(currencies) > 1:
        problems.append(f"mixed currencies {sorted(currencies)}; not converted")
    if len(taxes) > 1 or "unstated" in taxes:
        problems.append(f"tax basis unclear or mixed {sorted(taxes)}")
        asks.append("State all prices on one tax basis (excluding or including tax).")

    stated = None
    if totals:
        values = {(_dec(t.unit_price) * _dec(t.quantity), t.currency.upper()) for t in totals}
        stated = str(next(iter(values))[0])
        if len(values) > 1 or (subtotal is not None and next(iter(values)) != (subtotal, next(iter(currencies), None))):
            problems.append(f"stated total {stated} does not match priced lines {subtotal}")
            asks.append(f"Reconcile the stated total with the line items (lines sum to {subtotal}).")

    comparable = None if problems else str(subtotal + sum((Decimal(l.amount) for l in options), Decimal(0)))
    if problems and not asks:
        asks.append("Provide an itemised price covering the full required scope: " + "; ".join(problems))

    # Eligibility. A scope exclusion that the bid prices as an option is resolved commercially.
    optioned = {l.scope_id for l in options}
    ineligible, conditional = [], []
    for f in comp.findings:
        label = f"{f.requirement_id} {f.item or f.field}: {f.status}"
        if f.status == "deviates" and f.field != "scope" and any(
                r.requirement_id == f.requirement_id and r.criticality == "critical" for r in comp.requirements):
            ineligible.append(label)
        elif f.item in optioned and f.field == "scope":
            conditional.append(f"{label} (priced as option)")
        elif f.status != "complies" or f.review_required:
            conditional.append(label)
    if not comp.findings:
        conditional.append("no requirements were checked")
    eligibility = "ineligible" if ineligible else "conditional" if conditional else "eligible"

    confidence = 0.0 if problems else min((f.confidence for f in comp.findings), default=0.0)
    return BidComparison(
        bid_id=doc.document_id, filename=doc.filename, compliance_run_id=comp.run.run_id, cost_lines=lines,
        currency=currencies.pop() if len(currencies) == 1 else None,
        tax_basis=taxes.pop() if len(taxes) == 1 else None,
        stated_total=stated, known_subtotal=None if subtotal is None else str(subtotal),
        comparable_total=comparable, unresolved_scope=unresolved, eligibility=eligibility,
        eligibility_reasons=ineligible + conditional + problems, clarification_requests=asks,
        confidence=confidence, review_required=bool(problems) or eligibility != "eligible")


def _recommend(comps: list[BidComparison]) -> tuple[list[str], str | None, str]:
    ranked = [c for c in comps if c.comparable_total is not None and c.eligibility != "ineligible"]
    if not ranked:
        return [], None, "No award recommendation: no bid has a complete comparable total and passes critical checks."
    if len({(c.currency, c.tax_basis) for c in ranked}) > 1:
        return [], None, "No ranking: complete bids differ in currency or tax basis, and nothing is converted."
    ranked.sort(key=lambda c: Decimal(c.comparable_total))
    ids = [c.bid_id for c in ranked]
    best = ranked[0]
    if len(ranked) > 1 and Decimal(ranked[1].comparable_total) == Decimal(best.comparable_total):
        return ids, None, "No single recommendation: the lowest comparable totals are tied."
    text = f"{best.filename} has the lowest complete comparable total ({best.currency} {best.comparable_total}, {best.tax_basis})."
    if best.eligibility != "eligible":
        text += " Conditional on resolving its open items."
    open_bids = [c.filename for c in comps if c.comparable_total is None and c.eligibility != "ineligible"]
    if open_bids:
        text += f" Not final: {', '.join(open_bids)} could not be fully priced and may change the order."
    return ids, best.bid_id, text


def level_bids(spec: Path, bids: list[tuple[Path, ComplianceResult]], backend: Backend | None = None) -> LevelingResult:
    backend = backend or get_backend()
    t0, started = time.perf_counter(), datetime.now(timezone.utc).isoformat()
    spec_id = load_pdf(spec).document_id
    if not bids:
        raise StaleEvidence("no bids supplied")

    # Check every input before spending model time on any of them.
    loaded = []
    for path, comp in bids:
        doc = load_pdf(path)
        # ponytail: spec and bid hashes are verified; supporting data sheets are not re-read here.
        if comp.specification_id != spec_id:
            raise StaleEvidence(f"compliance run {comp.run.run_id} was made against a different specification; rerun check_compliance")
        if comp.bid_id != doc.document_id:
            raise StaleEvidence(f"compliance run {comp.run.run_id} does not match {path.name} (changed or wrong file); rerun check_compliance")
        loaded.append((doc, comp))
    if len({d.document_id for d, _ in loaded}) != len(loaded):
        raise StaleEvidence("the same bid was supplied twice")
    if any(c.requirements != loaded[0][1].requirements for _, c in loaded):
        raise StaleEvidence("compliance runs extracted different requirement sets; rerun them all with one backend")

    errors, usage, comps = [], [], []
    for doc, comp in loaded:
        raw, u = backend.extract_costs(doc)
        usage.append(u)
        comps.append(_compare_bid(doc, comp, raw, errors))

    ranking, best, text = _recommend(comps)
    inputs = {spec.name: spec_id} | {d.filename: d.document_id for d, _ in loaded}
    run = Run(run_id=uuid.uuid4().hex, backend=backend.name, model_revision=backend.model_revision,
              prompt_hash=backend.prompt_hash, input_hashes=inputs, started_at=started,
              latency_ms=int((time.perf_counter() - t0) * 1000),
              usage={"calls": [u for u in usage if u]} if any(usage) else None, errors=errors)
    review = best is None or any(c.review_required for c in comps)
    return LevelingResult(run=run, specification_id=spec_id, comparisons=comps, ranking=ranking,
                          recommended_bid_id=best, recommendation=text, review_required=review)
