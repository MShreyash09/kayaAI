import sys
from pathlib import Path

import anyio
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from make_dev_packet import make  # noqa: E402

from amber_ups.backends.heuristic import HeuristicBackend  # noqa: E402
from amber_ups.compliance import check_compliance  # noqa: E402
from amber_ups.leveling import StaleEvidence, level_bids  # noqa: E402

VARIANTS = ("base", "excl_commissioning", "optional_commissioning")


def packet(d):
    made = {v: make(d, v) for v in VARIANTS}
    spec, sheet = made["base"]["specification"], made["base"]["datasheet"]
    # Spec and sheet are rewritten per variant; check compliance only after all files exist.
    return spec, [(m["bid"], check_compliance(spec, m["bid"], [sheet])) for m in made.values()]


def by_name(result):
    return {c.filename: c for c in result.comparisons}


def test_three_bids_leveled(tmp_path):
    spec, bids = packet(tmp_path)
    r = level_bids(spec, bids)
    a, b, c = (by_name(r)[f"bid_{x}.pdf"] for x in "abc")
    assert a.comparable_total == "5450000" and a.eligibility == "eligible"
    # Cheapest headline price, but required scope is excluded and unpriced.
    assert b.known_subtotal == "4850000" and b.comparable_total is None
    assert b.unresolved_scope == ["commissioning"] and b.clarification_requests
    # 3,900,000 + 2*580,000 + 50,000 + 150,000 option
    assert c.comparable_total == "5260000" and c.eligibility == "conditional"
    assert r.recommended_bid_id == c.bid_id
    assert "bid_b.pdf" in r.recommendation and "Not final" in r.recommendation
    assert all(line.evidence.verified for x in r.comparisons for line in x.cost_lines)


def test_changed_bid_requires_new_compliance_run(tmp_path):
    spec, bids = packet(tmp_path)
    path = bids[1][0]
    path.write_bytes(bids[0][0].read_bytes() + b"\n% revised")
    with pytest.raises(StaleEvidence, match="rerun check_compliance"):
        level_bids(spec, bids)


class Tampered(HeuristicBackend):
    """A model that misreports a price or the currency."""

    def __init__(self, **change):
        self.change = change

    def extract_costs(self, doc):
        items, u = super().extract_costs(doc)
        return [items[0].model_copy(update=self.change), *items[1:]], u


@pytest.mark.parametrize("change", [{"unit_price": "1"}, {"currency": "USD"}, {"quantity": "7"}])
def test_invented_price_blocks_total(tmp_path, change):
    spec, bids = packet(tmp_path)
    r = level_bids(spec, bids[:1], backend=Tampered(**change))
    assert r.comparisons[0].comparable_total is None and r.recommended_bid_id is None
    assert r.run.errors


def test_mixed_tax_basis_and_wrong_total_block(tmp_path):
    spec, bids = packet(tmp_path)
    r = level_bids(spec, bids[:1], backend=Tampered(tax_basis="unstated"))
    assert r.comparisons[0].comparable_total is None

    class Dropped(HeuristicBackend):
        def extract_costs(self, doc):
            items, u = super().extract_costs(doc)
            return [i for i in items if i.scope_id != "batteries"], u

    c = level_bids(spec, bids[:1], backend=Dropped()).comparisons[0]
    assert c.comparable_total is None and any("does not match" in x for x in c.eligibility_reasons)


def test_both_tools_over_mcp(tmp_path):
    from mcp.client import Client
    from mcp.client.stdio import StdioServerParameters

    for v in VARIANTS:
        make(tmp_path / "data" / "p", v)
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "amber_ups.mcp_server"], cwd=str(tmp_path),
        env={"AMBER_DATA_DIR": str(tmp_path / "data"), "AMBER_RUNS_DIR": str(tmp_path / "runs"), "MODEL_BACKEND": "heuristic"})

    async def call():
        async with Client(params) as c:
            bids = []
            for x in "abc":
                r = await c.call_tool("check_compliance", {"specification": "p/specification.pdf", "bid": f"p/bid_{x}.pdf",
                                                           "supporting": ["p/datasheet_syn_ups.pdf"]})
                bids.append({"bid": f"p/bid_{x}.pdf", "compliance_run_id": r.structured_content["run"]["run_id"]})
            ok = await c.call_tool("level_bids", {"specification": "p/specification.pdf", "bids": bids})
            bad = await c.call_tool("level_bids", {"specification": "p/specification.pdf",
                                                   "bids": [{"bid": "p/bid_a.pdf", "compliance_run_id": "../x"}]})
            return ok, bad

    ok, bad = anyio.run(call)
    assert not ok.is_error and len(ok.structured_content["comparisons"]) == 3
    assert bad.is_error and "run check_compliance" in bad.content[0].text


@pytest.mark.parametrize("line", ["Batteries: 2 units at INR 600,000", "Batteries: 2 nos INR 600,000"])
def test_quantity_must_match_the_line(line):
    from amber_ups.leveling import _verify_cost
    from amber_ups.schemas import Document, ExtractedCost, Page

    doc = Document(document_id="d", filename="x.pdf", pages=[Page(page=1, text=line)])
    cost = ExtractedCost(scope_id="batteries", quantity="2", unit_price="600,000", currency="INR", page=1, quote=line)
    assert _verify_cost(cost, doc).verified
    assert not _verify_cost(cost.model_copy(update={"quantity": "1"}), doc).verified


def test_explicit_option_label_resolves_model_scope(tmp_path):
    class MisclassifiedOption(HeuristicBackend):
        def extract_costs(self, doc):
            items, usage = super().extract_costs(doc)
            return [i.model_copy(update={"scope_id": "other", "optional": False}) if i.optional else i
                    for i in items], usage

    spec, bids = packet(tmp_path)
    comparison = level_bids(spec, bids[2:], MisclassifiedOption()).comparisons[0]
    assert comparison.comparable_total == "5260000"
    assert comparison.eligibility == "conditional"


def test_model_price_fields_require_numeric_strings():
    from pydantic import ValidationError
    from amber_ups.backends.local import _Costs

    line = dict(scope_id="installation", unit_price="1,250.50", quantity="2",
                currency="USD", page=1, quote="Installation: 2 x USD 1,250.50")
    assert _Costs.model_validate({"items": [line]}).items[0].quantity == "2"
    for invalid in [{"unit_price": "USD 1,250.50"}, {"quantity": "2 x"}]:
        with pytest.raises(ValidationError):
            _Costs.model_validate({"items": [line | invalid]})
