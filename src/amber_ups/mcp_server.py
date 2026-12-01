"""MCP server (stdio). Run: uv run amber-ups-mcp

Paths are resolved inside AMBER_DATA_DIR (default ./data); anything outside is refused.
Every result is also written to AMBER_RUNS_DIR (default ./runs) for audit.
"""

import os
import re
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel

from .compliance import check_compliance as _check
from .leveling import StaleEvidence
from .leveling import level_bids as _level
from .schemas import ComplianceResult, LevelingResult

DATA = Path(os.environ.get("AMBER_DATA_DIR", "data")).resolve()
RUNS = Path(os.environ.get("AMBER_RUNS_DIR", "runs")).resolve()

server = MCPServer("amber-ups", instructions="UPS procurement specialists: specification/submittal compliance and bid leveling with cited evidence.")


def _resolve(rel: str) -> Path:
    p = (DATA / rel).resolve()
    if not p.is_relative_to(DATA) or not p.is_file():
        raise ToolError(f"{rel!r} is not a file inside the data directory")
    return p


@server.tool()
def check_compliance(specification: str, bid: str, supporting: list[str] | None = None) -> ComplianceResult:
    """Check a UPS bid/submittal against a specification.

    Args:
        specification: PDF path relative to the data directory, e.g. "dev/packet01/specification.pdf".
        bid: bid or submittal PDF path relative to the data directory.
        supporting: optional data sheets offered with the bid.

    Returns findings (complies/deviates/missing/conflicting) with verified citations on both
    sides, a 0-1 evidence confidence, and review_required when a person must decide.
    """
    result = _check(_resolve(specification), _resolve(bid), [_resolve(s) for s in supporting or []])
    return _save(result)


class BidInput(BaseModel):
    bid: str
    compliance_run_id: str


@server.tool()
def level_bids(specification: str, bids: list[BidInput]) -> LevelingResult:
    """Compare UPS bids on the specification's required scope.

    Args:
        specification: same PDF path used for check_compliance.
        bids: one entry per bid: its PDF path and the run_id returned by check_compliance for it.

    Returns cost lines with citations, known subtotals, comparable totals (null while required
    scope is unpriced), clarification requests, and a conditional recommendation when justified.
    """
    pairs = []
    for b in bids:
        saved = RUNS / f"{b.compliance_run_id}.json"
        if not re.fullmatch(r"[0-9a-f]{32}", b.compliance_run_id) or not saved.is_file():
            raise ToolError(f"no compliance run {b.compliance_run_id!r}; run check_compliance for {b.bid} first")
        try:
            comp = ComplianceResult.model_validate_json(saved.read_text(encoding="utf-8"))
        except ValueError:
            raise ToolError(f"run {b.compliance_run_id!r} is not a compliance result")
        pairs.append((_resolve(b.bid), comp))
    try:
        return _save(_level(_resolve(specification), pairs))
    except StaleEvidence as e:
        raise ToolError(str(e))


def _save(result):
    RUNS.mkdir(parents=True, exist_ok=True)
    (RUNS / f"{result.run.run_id}.json").write_text(result.model_dump_json(indent=2), encoding="utf-8")
    return result


def main() -> None:
    server.run("stdio")


if __name__ == "__main__":
    main()
