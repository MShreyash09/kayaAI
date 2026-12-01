"""Versioned shared contracts. Both specialists read and write these records."""

from typing import Literal

from pydantic import BaseModel, Field

SCHEMA_VERSION = "0.1"

# The eight day-one checks. Scope items (batteries, commissioning, other commercial
# inclusions) share field="scope" and are distinguished by `item`.
FieldName = Literal["identity", "rated_power", "voltage", "phases", "delivery_weeks", "scope"]
Operator = Literal["eq", "ge", "le", "included"]
Status = Literal["complies", "deviates", "missing", "conflicting"]


class SourceRef(BaseModel):
    document_id: str = Field(description="SHA-256 of the original file")
    page: int = Field(ge=1, description="One-based PDF page index (not the printed label)")
    quote: str
    verified: bool = False
    problem: str | None = None


class Page(BaseModel):
    page: int
    text: str


class Document(BaseModel):
    document_id: str
    filename: str
    pages: list[Page]


class Extracted(BaseModel):
    """One raw item as a backend returns it, before validation."""

    field: FieldName
    item: str | None = None
    operator: Operator | None = None  # requirements only
    value: str
    unit: str | None = None
    criticality: Literal["critical", "major", "minor"] = "critical"
    page: int
    quote: str


class Requirement(BaseModel):
    requirement_id: str
    field: FieldName
    item: str | None = None
    operator: Operator
    expected_value: str
    unit: str | None = None
    criticality: Literal["critical", "major", "minor"]
    requirement_sources: list[SourceRef]


class OfferFact(BaseModel):
    field: FieldName
    item: str | None = None
    value: str
    unit: str | None = None
    sources: list[SourceRef]


class Finding(BaseModel):
    requirement_id: str
    bid_id: str
    field: FieldName
    item: str | None = None
    offered_value: str | None
    status: Status
    rationale: str
    requirement_sources: list[SourceRef]
    offer_sources: list[SourceRef]
    confidence: float = Field(ge=0, le=1)
    review_required: bool
    review_reason: str | None = None


class Run(BaseModel):
    schema_version: str = SCHEMA_VERSION
    run_id: str
    backend: str
    model_revision: str
    prompt_hash: str | None
    input_hashes: dict[str, str]
    started_at: str
    latency_ms: int
    usage: dict | None = None
    errors: list[str] = []


class ComplianceResult(BaseModel):
    schema_version: str = SCHEMA_VERSION
    run: Run
    specification_id: str
    bid_id: str
    requirements: list[Requirement]
    findings: list[Finding]
    review_rate: float


# --- Bid leveling ---

CostKind = Literal["line", "total"]


class ExtractedCost(BaseModel):
    """One raw price statement as a backend returns it, before validation."""

    kind: CostKind = "line"
    scope_id: str = Field(description="equipment, batteries, commissioning, installation, freight, other, or total")
    quantity: str = "1"
    unit_price: str
    currency: str
    tax_basis: Literal["excl_tax", "incl_tax", "unstated"] = "unstated"
    optional: bool = False
    page: int
    quote: str


class CostLine(BaseModel):
    scope_id: str
    quantity: str
    unit_price: str
    amount: str
    currency: str
    tax_basis: str
    inclusion_status: Literal["included", "optional"]
    evidence: SourceRef


class BidComparison(BaseModel):
    bid_id: str
    filename: str
    compliance_run_id: str
    cost_lines: list[CostLine]
    currency: str | None
    tax_basis: str | None
    stated_total: str | None
    known_subtotal: str | None = Field(description="Sum of verified base-price lines; not necessarily the full cost")
    comparable_total: str | None = Field(description="Full required scope, or null if anything required is unresolved")
    unresolved_scope: list[str]
    eligibility: Literal["eligible", "conditional", "ineligible"]
    eligibility_reasons: list[str]
    clarification_requests: list[str]
    confidence: float = Field(ge=0, le=1)
    review_required: bool


class LevelingResult(BaseModel):
    schema_version: str = SCHEMA_VERSION
    run: Run
    specification_id: str
    comparisons: list[BidComparison]
    ranking: list[str] = Field(description="bid_ids with a comparable total and not ineligible, cheapest first")
    recommended_bid_id: str | None
    recommendation: str
    review_required: bool
