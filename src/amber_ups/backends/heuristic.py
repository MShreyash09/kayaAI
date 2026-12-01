"""Line-based regex extractor: offline, deterministic, no model.

Mock/baseline backend for pipeline tests and the single-rule baseline. It knows phrasing
patterns, not answers. ponytail: one line = one fact; sentences that wrap across PDF lines
are missed. The local LLM backend is the path for real layouts.
"""

import re

from ..schemas import Document, Extracted, ExtractedCost
from .base import Role

IDENTITY = re.compile(r"(?i:model|part|catalog(?:ue)?|reference|configuration)\s*(?i:no\.?|number|code)?\s*[:#]?\s*([A-Z0-9][A-Z0-9-]*\d[A-Z0-9-]*[A-Z0-9])")
POWER = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(kVA|kW)\b", re.I)
VOLTAGE = re.compile(r"(?<![\d/])(\d{3})\s*V(?:AC)?\b(?!\s*/)", re.I)
PHASES = re.compile(r"\b(three|3|single|1)[\s-]*phase", re.I)
WEEKS = re.compile(r"(\d+)(?:\s*(?:-|to)\s*(\d+))?\s*weeks?\b", re.I)
DELIVERY_WORDS = re.compile(r"deliver|lead[\s-]*time|dispatch|ship", re.I)
SCOPE_ITEMS = {
    "batteries": re.compile(r"batter(?:y|ies)", re.I),
    "commissioning": re.compile(r"commissioning|start[\s-]?up", re.I),
    "installation": re.compile(r"installation", re.I),
    "freight": re.compile(r"freight|transport(?:ation)? to site|delivery to site", re.I),
}
EXCLUDED = re.compile(r"exclud|not included|by others|not in (?:our )?scope|not part of", re.I)
INCLUDED = re.compile(r"\binclud(?:e|ed|es|ing)\b|\bsupplied\b", re.I)
REQUIREMENT_WORDS = re.compile(r"\b(?:shall|must|required|minimum|not less than|at least|within|maximum)\b", re.I)
SOFT = re.compile(r"\b(?:should|preferred|desirable)\b", re.I)


# "<label>: <qty> x <CUR> <unit price> [excl./incl. tax]"  and  "Total ...: <CUR> <amount> [...]"
PRICE = re.compile(r"^(?P<label>[^:]+):\s*(?:(?P<qty>\d+)\s*x\s*)?(?P<cur>INR|USD|EUR|GBP)\s*(?P<price>\d[\d,]*(?:\.\d+)?)(?P<rest>.*)$")
TAX = {"excl_tax": re.compile(r"excl\w*\.?\s*(?:of\s*)?(?:GST|VAT|tax)", re.I),
       "incl_tax": re.compile(r"incl\w*\.?\s*(?:of\s*)?(?:GST|VAT|tax)", re.I)}


def _cost(line: str, page: int) -> ExtractedCost | None:
    m = PRICE.match(line)
    if not m:
        return None
    label = m["label"]
    is_total = bool(re.search(r"\btotal\b", label, re.I))
    scope = "total" if is_total else next((k for k, p in SCOPE_ITEMS.items() if p.search(label)), None)
    scope = scope or ("equipment" if re.search(r"\bUPS\b", label) else "other")
    tax = next((k for k, p in TAX.items() if p.search(m["rest"])), "unstated")
    return ExtractedCost(kind="total" if is_total else "line", scope_id=scope, quantity=m["qty"] or "1",
                         unit_price=m["price"], currency=m["cur"], tax_basis=tax,
                         optional=bool(re.search(r"\boption", label, re.I)), page=page, quote=line)


def _line_items(line: str, role: Role) -> list[dict]:
    out = []
    if m := IDENTITY.search(line):
        out.append(dict(field="identity", value=m[1], operator="eq"))
    for m in POWER.finditer(line):
        out.append(dict(field="rated_power", value=m[1].replace(",", ""), unit=m[2], operator="ge"))
    if (m := VOLTAGE.search(line)) and len(VOLTAGE.findall(line)) == 1:
        out.append(dict(field="voltage", value=m[1], unit="V", operator="eq"))
    if m := PHASES.search(line):
        out.append(dict(field="phases", value="3" if m[1].lower() in ("three", "3") else "1", operator="eq"))
    if DELIVERY_WORDS.search(line) and (m := WEEKS.search(line)):
        out.append(dict(field="delivery_weeks", value=m[2] or m[1], unit="weeks", operator="le"))
    for item, pat in SCOPE_ITEMS.items():
        if not pat.search(line):
            continue
        if EXCLUDED.search(line):
            out.append(dict(field="scope", item=item, value="excluded", operator="included"))
        elif INCLUDED.search(line):
            out.append(dict(field="scope", item=item, value="included", operator="included"))
    return out


class HeuristicBackend:
    name = "heuristic"
    model_revision = "regex-v1"
    prompt_hash = None

    def extract(self, doc: Document, role: Role) -> tuple[list[Extracted], dict | None]:
        items = []
        for page in doc.pages:
            for line in page.text.splitlines():
                line = line.strip()
                if not line or (role == "requirement" and not REQUIREMENT_WORDS.search(line)):
                    continue
                for it in _line_items(line, role):
                    if role == "requirement":
                        it["criticality"] = "major" if SOFT.search(line) else "critical"
                    else:
                        it.pop("operator")
                    items.append(Extracted(page=page.page, quote=line, **it))
        return items, None

    def extract_costs(self, doc: Document) -> tuple[list[ExtractedCost], dict | None]:
        found = (_cost(line.strip(), p.page) for p in doc.pages for line in p.text.splitlines())
        return [c for c in found if c], None
