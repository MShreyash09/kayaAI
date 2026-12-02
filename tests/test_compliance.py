import json
import sys
from pathlib import Path

import anyio
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from make_dev_packet import make, write_pdf  # noqa: E402

from amber_ups import evidence, rules  # noqa: E402
from amber_ups.compliance import check_compliance  # noqa: E402
from amber_ups.schemas import Document, OfferFact, Page, Requirement, SourceRef  # noqa: E402


def run(tmp_path, variant="base"):
    p = make(tmp_path / variant, variant)
    return check_compliance(p["specification"], p["bid"], [p["datasheet"]])


def by_item(result):
    return {(f.field, f.item): f for f in result.findings}


def test_base_packet_complies_with_verified_two_sided_citations(tmp_path):
    r = run(tmp_path)
    assert len(r.findings) == 8
    for f in r.findings:
        assert f.status == "complies", f
        assert f.requirement_sources and f.offer_sources
        assert all(s.verified for s in f.requirement_sources + f.offer_sources)
    assert by_item(r)[("scope", "batteries")].requirement_sources[0].page == 2


def test_changed_exclusion_flips_only_that_finding(tmp_path):
    base, changed = by_item(run(tmp_path)), by_item(run(tmp_path, "excl_commissioning"))
    f = changed[("scope", "commissioning")]
    assert f.status == "deviates" and "excluded" in f.rationale
    assert "Commissioning is excluded" in f.offer_sources[0].quote
    assert {k: v.status for k, v in changed.items() if k != ("scope", "commissioning")} == \
           {k: v.status for k, v in base.items() if k != ("scope", "commissioning")}


DOC = Document(document_id="d1", filename="x.pdf", pages=[Page(page=1, text="Rated power: 100 kW"), Page(page=2, text="Other")])


def test_voltage_in_option_list_is_not_a_selected_setting(tmp_path):
    from amber_ups.backends.heuristic import HeuristicBackend
    from amber_ups.schemas import Extracted

    class FirstOption(HeuristicBackend):
        def extract(self, doc, role):
            items, usage = super().extract(doc, role)
            if doc.filename.startswith("datasheet"):
                items.append(Extracted(field="voltage", value="380", unit="V", page=1, quote="380/400"))
            return items, usage

    p = make(tmp_path)
    result = check_compliance(p["specification"], p["bid"], [p["datasheet"]], FirstOption())
    assert by_item(result)["voltage", None].status == "complies"


def test_supporting_sheet_cannot_commit_bidder_to_scope_or_delivery(tmp_path):
    p = make(tmp_path)
    write_pdf(p["bid"], [["Battery cabinets are excluded."]])
    write_pdf(p["datasheet"], [["Included Battery Modules 0", "Usually ships within 2 weeks",
                                "Rated output: 100 kW"]])
    findings = by_item(check_compliance(p["specification"], p["bid"], [p["datasheet"]]))
    assert findings["scope", "batteries"].status == "deviates"
    assert findings["delivery_weeks", None].status == "missing"
    assert findings["rated_power", None].status == "complies"


@pytest.mark.parametrize("ref,value,problem", [
    (SourceRef(document_id="d1", page=1, quote="Rated power: 120 kW"), "120", "not found"),
    (SourceRef(document_id="d1", page=2, quote="Rated power: 100 kW"), "100", "on page 1"),
    (SourceRef(document_id="d1", page=1, quote="Rated power: 100 kW"), "120", "not present"),
    (SourceRef(document_id="nope", page=1, quote="x"), None, "unknown document"),
    (SourceRef(document_id="d1", page=9, quote="x"), None, "out of range"),
])
def test_unsupported_citations_rejected(ref, value, problem):
    out = evidence.verify(ref, {"d1": DOC}, value)
    assert not out.verified and problem in out.problem


def req(**kw):
    base = dict(requirement_id="R1", field="rated_power", operator="ge", expected_value="100", unit="kW", criticality="critical", requirement_sources=[])
    return Requirement(**base | kw)


def fact(value, unit=None, field="rated_power", item=None):
    return OfferFact(field=field, item=item, value=value, unit=unit, sources=[])


def test_kva_is_not_equated_with_kw():
    status, why, _, conf = rules.compare(req(), [fact("120", "kVA")])
    assert status == "missing" and "kVA" in why and conf < rules.REVIEW_THRESHOLD


def test_absent_evidence_is_missing_not_complies():
    assert rules.compare(req(field="scope", item="batteries", operator="included", unit=None, expected_value="included"), [])[0] == "missing"


def test_disagreeing_offer_facts_conflict():
    assert rules.compare(req(), [fact("100", "kW"), fact("90", "kW")])[0] == "conflicting"


def test_below_minimum_deviates():
    assert rules.compare(req(), [fact("90", "kW")])[0] == "deviates"


def test_independent_mcp_client(tmp_path):
    from mcp.client import Client
    from mcp.client.stdio import StdioServerParameters

    make(tmp_path / "data" / "p", "excl_commissioning")
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "amber_ups.mcp_server"], cwd=str(tmp_path),
        env={"AMBER_DATA_DIR": str(tmp_path / "data"), "AMBER_RUNS_DIR": str(tmp_path / "runs"), "MODEL_BACKEND": "heuristic"})

    async def call():
        async with Client(params) as c:
            ok = await c.call_tool("check_compliance", {"specification": "p/specification.pdf", "bid": "p/bid_b.pdf", "supporting": ["p/datasheet_syn_ups.pdf"]})
            bad = await c.call_tool("check_compliance", {"specification": "../../etc/passwd", "bid": "p/bid_a.pdf"})
            return ok, bad

    ok, bad = anyio.run(call)
    assert not ok.is_error
    findings = {(f["field"], f["item"]): f["status"] for f in ok.structured_content["findings"]}
    assert findings[("scope", "commissioning")] == "deviates"
    assert bad.is_error
    assert len(list((tmp_path / "runs").glob("*.json"))) == 1
    json.loads(next((tmp_path / "runs").glob("*.json")).read_text())
