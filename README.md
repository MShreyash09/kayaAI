**Private UPS procurement specialists — early build**

Student division, Track 03 of the Kaya Grand Challenge. Two connected specialists check UPS specification compliance and compare bids on a common scope. The intended deployment runs inside the customer's environment without external AI API dependencies.

**Status (Dec 5):** both MCP tools work with the offline regex backend and with two hosted models (below). The `local` backend (self-hosted open-weight model over an OpenAI-compatible endpoint) is implemented but **has not been run**: we had no GPU or local compute for it. All model results below came from hosted APIs, not a private deployment. No held-out benchmark yet; results are on development packets only.

## Results so far (development packets, hosted models)

Every finding below was produced end to end: PDF text → model extraction → quote checked against the cited page → deterministic rule. Raw runs are written to `./runs/`.

| Packet / bid | Expected | Regex (offline) | gpt-4o-mini (OpenRouter) | DeepSeek v4.1 flash (Jarvis Labs API) |
|---|---|---|---|---|
| packet02 `bid.pdf` | identity ✓, power ✓, batteries deviate, delivery missing | match | match | match |
| packet02 `bid_revised.pdf` | same, batteries comply | match | match | match |
| packet01 bids A/B/C (8 checks each) | A all comply; B excludes commissioning; C excludes it from the base offer and prices it as an option | – | match after voltage-option fix | not run |
| packet01 `level_bids` A/B/C | A ₹54,50,000; B unpriced commissioning; C ₹52,60,000 | – | match, 11/11 price citations verified | not run |

Early DeepSeek runs extracted only the identity requirement under provider-constrained JSON decoding; the backend now validates locally for that endpoint (`backends/local.py`). Those failed runs are kept in `runs/`.

| Backend | Model | Time per compliance run | Cost per compliance run |
|---|---|---|---|
| `heuristic` | none (regex) | 0.2–0.5 s | $0 |
| `cloud` | `openai/gpt-4o-mini` via OpenRouter | 19–59 s (includes our ≥20 s spacing between requests for rate limits) | ~$0.0003–0.0008 (≈3.3k input + 0.4k output tokens) |
| `cloud` | `deepseek-v4.1-flash-1017` via Jarvis Labs | 2.3–2.5 s | not reported by the provider; ≈3.8k input + 0.5k output tokens |
| `local` | any vLLM/Ollama-served open-weight model | not measured | not measured |

`level_bids` on three bids with gpt-4o-mini: ~62 s, ~$0.0009.

## Manufacturer-sheet development case

Run `uv run python scripts/make_manufacturer_packet.py` to create the fictional tender and both offers. Save the [Schneider Electric GVSUPS100KHS sheet hosted by Wallco](https://www.wallcoinc.com/v/vspfiles/files/PDF/Galaxy%20VS_GVSUPS100KHS.pdf) as `data/dev/packet02/GVSUPS100KHS.pdf`. The local test used the September 19, 2023 sheet retrieved December 2, 2026, SHA-256 `231581635ba4e469caebbb3dfc1ccea253dbc7e753e8aa0512941434237c5c0c`. The repository distributes only the generator for the fictional documents.

Call `check_compliance` with `dev/packet02/specification.pdf`, either bid in that folder, and the sheet as a supporting document. Expected findings for both offers are matching identity, sufficient rated power and missing delivery commitment. Battery scope deviates for `bid.pdf` and complies for `bid_revised.pdf`. Supporting sheets can establish equipment characteristics. Commercial scope and delivery commitments must come from the bid.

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
| `cloud` | Opt-in testing via an OpenAI-compatible Chat Completions endpoint with JSON Schema support. Set `LLM_BASE_URL`, `LLM_MODEL`, and `LLM_API_KEY` in the git-ignored `.env`, then launch with `uv run --env-file .env amber-ups-mcp`. This sends extracted document text to the configured provider. |

Every quote a backend returns is checked against the cited page; numeric/identity values must appear in the quote. Failed citations are dropped (offer) or force human review (requirement).

