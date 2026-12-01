**Private UPS procurement specialists — early build**

Student division, Track 03 of the Kaya Grand Challenge. Two connected specialists check UPS specification compliance and compare bids on a common scope. The intended deployment runs inside the customer's environment without external AI API dependencies.

**Status (Dec 1):** the day-one skeleton works on a laptop: `check_compliance` and `level_bids` over MCP, cited findings, deterministic rules, and a regex `heuristic` backend. The `local` (vLLM) backend is written but **not yet run against a model**. No GPU has been provisioned and no benchmark results are claimed. All test documents are synthetic.

## Run

```sh
uv sync
uv run python scripts/make_dev_packet.py      # writes SYNTHETIC spec, data sheet and three bids to data/dev/packet01
uv run pytest -q                              # rules, citation checks, changed-input, stdio MCP client
uv run amber-ups-mcp                          # stdio MCP server; paths are relative to ./data
```

MCP tool `check_compliance(specification, bid, supporting?)` returns findings with status `complies | deviates | missing | conflicting`, verified citations (document SHA-256, 1-based PDF page, verbatim quote) for both requirement and offer, a 0–1 evidence confidence (fixed policy `v1`, not calibrated), and `review_required`. Each run is saved to `./runs/`.

MCP tool `level_bids(specification, bids=[{bid, compliance_run_id}])` reuses those saved runs and refuses them if the spec or bid file changed. It returns cited price lines, a known subtotal, and a `comparable_total` that stays null while any required scope is unpriced, currencies or tax bases are mixed or unstated, or the stated total does not match the lines. Nothing is estimated or converted; a recommendation is marked "Not final" while another viable bid cannot be fully priced.

Known limits: one price per line in the form `label: qty x CUR price excl./incl. tax` for the `heuristic` backend; supporting data sheets are not re-hashed at leveling time; no discounts, lump-sum bundles or line-level tax rates.

| `MODEL_BACKEND` | What it is |
|---|---|
| `heuristic` (default) | Line-based regex. Offline, no model. One line = one fact; misses wrapped sentences. |
| `local` | OpenAI-compatible endpoint (vLLM). Needs `LOCAL_LLM_URL`, `LOCAL_LLM_MODEL`, `LOCAL_LLM_REVISION`. No cloud fallback. Prompts in `prompts/`. |

Every quote a backend returns is checked against the cited page; numeric/identity values must appear in the quote. Failed citations are dropped (offer) or force human review (requirement).

