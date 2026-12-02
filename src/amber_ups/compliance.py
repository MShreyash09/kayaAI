"""check_compliance: specification + bid (+ supporting docs) -> cited findings."""

import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import evidence, rules
from .backends.base import Backend, get_backend
from .documents import load_pdf
from .schemas import ComplianceResult, Extracted, Finding, OfferFact, Requirement, Run, SourceRef


VOLTAGE_OPTIONS = re.compile(r"\b\d{2,4}(?:\s*V(?:AC)?\b)?(?:\s*(?:/|[-–]|\bor\b)\s*\d{2,4}(?:\s*V(?:AC)?\b)?)+", re.I)


def _only_voltage_option(line: str, value: str) -> bool:
    number = re.compile(rf"(?<!\d){re.escape(value)}(?!\d)")
    return bool(number.search(line) and not number.search(VOLTAGE_OPTIONS.sub("", line)))


def _ref(doc_id: str, it: Extracted, docs) -> SourceRef:
    # phases ("three-phase") and scope ("by others") are worded, not literal values; the rest must appear in the quote.
    claimed = it.value if it.field in ("identity", "rated_power", "voltage", "delivery_weeks") else None
    return evidence.verify(SourceRef(document_id=doc_id, page=it.page, quote=it.quote), docs, claimed)


def check_compliance(spec: Path, bid: Path, supporting: list[Path] = (), backend: Backend | None = None) -> ComplianceResult:
    backend = backend or get_backend()
    t0, started = time.perf_counter(), datetime.now(timezone.utc).isoformat()
    spec_doc, bid_doc = load_pdf(spec), load_pdf(bid)
    offer_docs = [bid_doc, *map(load_pdf, supporting)]
    docs = {d.document_id: d for d in [spec_doc, *offer_docs]}
    usage, errors = [], []

    raw, u = backend.extract(spec_doc, "requirement")
    usage.append(u)
    requirements: list[Requirement] = []
    for it in raw:
        ref = _ref(spec_doc.document_id, it, docs)
        # Dedupe: the same requirement stated twice keeps both sources.
        for r in requirements:
            if (r.field, r.item, r.operator, r.expected_value, rules.unit(r.unit)) == (it.field, it.item, it.operator, it.value, rules.unit(it.unit)):
                r.requirement_sources.append(ref)
                break
        else:
            requirements.append(Requirement(
                requirement_id=f"R{len(requirements) + 1:02d}", field=it.field, item=it.item,
                operator=it.operator or ("included" if it.field == "scope" else "eq"),
                expected_value=it.value, unit=it.unit, criticality=it.criticality, requirement_sources=[ref]))

    if not requirements:
        errors.append("no requirements extracted from specification; nothing was checked")

    facts: list[OfferFact] = []
    for d in offer_docs:
        raw, u = backend.extract(d, "offer")
        usage.append(u)
        for it in raw:
            # Supporting data sheets describe equipment. Only the bid commits to supply and delivery.
            if d is not bid_doc and it.field in ("scope", "delivery_weeks"):
                continue
            ref = _ref(d.document_id, it, docs)
            if ref.verified and it.field == "voltage":
                # A shortened quote can hide the surrounding list of configurable voltages.
                lines = [line for line in d.pages[it.page - 1].text.splitlines()
                         if it.quote.casefold().strip() in line.casefold()]
                if all(_only_voltage_option(line, it.value) for line in lines or [it.quote]):
                    continue
            if ref.verified:
                facts.append(OfferFact(field=it.field, item=it.item, value=it.value, unit=it.unit, sources=[ref]))
            else:
                errors.append(f"rejected offer citation ({ref.problem}): {it.field}={it.value!r} p{it.page} {d.filename}")

    findings = []
    for req in requirements:
        relevant = [f for f in facts if f.field == req.field and (req.field != "scope" or f.item == req.item)]
        status, why, decisive, conf = rules.compare(req, relevant)
        reasons = []
        if not all(s.verified for s in req.requirement_sources):
            conf = 0.0
            reasons.append("requirement citation failed verification: " + "; ".join(s.problem for s in req.requirement_sources if s.problem))
        if status in ("missing", "conflicting"):
            reasons.append(why)
        if conf < rules.REVIEW_THRESHOLD and not reasons:
            reasons.append(f"confidence {conf} below {rules.REVIEW_THRESHOLD}")
        offer_sources = [s for f in relevant for s in f.sources] if status == "conflicting" else (decisive.sources if decisive else [])
        findings.append(Finding(
            requirement_id=req.requirement_id, bid_id=bid_doc.document_id, field=req.field, item=req.item,
            offered_value=decisive.value if decisive else None, status=status, rationale=why,
            requirement_sources=req.requirement_sources, offer_sources=offer_sources,
            confidence=conf, review_required=bool(reasons), review_reason="; ".join(reasons) or None))

    run = Run(
        run_id=uuid.uuid4().hex, backend=backend.name, model_revision=backend.model_revision,
        prompt_hash=backend.prompt_hash, input_hashes={d.filename: d.document_id for d in docs.values()},
        started_at=started, latency_ms=int((time.perf_counter() - t0) * 1000),
        usage={"calls": [u for u in usage if u]} if any(usage) else None, errors=errors)
    review = sum(f.review_required for f in findings)
    return ComplianceResult(run=run, specification_id=spec_doc.document_id, bid_id=bid_doc.document_id,
                            requirements=requirements, findings=findings,
                            review_rate=round(review / len(findings), 3) if findings else 0.0)
