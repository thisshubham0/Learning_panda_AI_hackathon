# VeriCheck (PS01) — Autonomous Hallucination Detection & Fact Verification Agent

An autonomous, precision-first verification agent that extracts atomic claims from AI-generated text, validates math and citations deterministically in code, retrieves ranked evidence (uploaded docs → Tavily basic search → Wikipedia), classifies claims with calibrated probabilities from the **Gemini Decisions API (`gemini-decision-2`)**, escalates uncertain claims to a persisted Human Review queue, and returns a minimally edited, citation-verified answer.

**Priorities:** Precision → Latency (`<10s` for a ~200-word input) → Cost.

---

## Architecture

```mermaid
flowchart TD
    A["Input Text + Optional Docs (.txt / .md / .pdf)"] --> B["1. EXTRACT (gemini-3.1-flash-lite, minimal thinking, JSON)"]
    B -->|"Max 20 atomic claims + contradiction pairs<br/>(opinions marked grey, skipped)"| C{"Route by claim type"}

    C -->|"math"| D1["2a. Safe AST Math Checker (no LLM, no eval)"]
    C -->|"citation"| D2["2b. Crossref / arXiv / SSRF-safe HTTP + Title Check"]
    C -->|"factual"| E["3. RETRIEVE (parallel, SQLite cached)"]
    D2 -->|"valid record/page snippet"| E
    D2 -->|"404 / clearly nonexistent"| F_FAB["Mark: fabricated_citation (red)"]

    E --> E1["Local BM25 (uploaded docs first)"]
    E --> E2["Tavily basic search (1 credit, deduped queries)"]
    E --> E3["Wikipedia API fallback"]
    E1 & E2 & E3 -->|"Top 3 snippets (<=500 chars, authority-ranked)"| F["4. VERIFY (gemini-decision-2, parallel)"]
    F -->|"No evidence found"| F_UNV["Mark: unverifiable (yellow)"]

    B -->|"candidate pairs"| G["4b. Internal Contradictions (noul decision)"]

    D1 & F_FAB & F_UNV & F & G --> H["5. ESCALATE (conf < 0.60 or unsupported/unverifiable)"]
    H --> I{"Any flagged claims?"}
    I -->|"No"| J["Return original text unchanged"]
    I -->|"Yes"| K["6. CORRECT (1 Flash-Lite call, [eN] IDs only)"]
    K --> L["Code maps [eN] -> links, strips unknown IDs & raw URLs"]
    L --> M["6b. Verify rewrites (1 decision call, noul per sentence)"]
    M --> N["SSE Stream + Side-by-Side Diff + Review Queue + Cost Log"]
```

### Color Semantics
- **Green:** `supported`
- **Red:** `contradicted`, `internal_contradiction`, `math_error`, `fabricated_citation`
- **Yellow:** `unsupported`, `unverifiable`, `needs_review`
- **Grey:** `opinion` (shown for context, not fact-checked)

---

## Setup Instructions

### Prerequisites
- Python 3.12+
- Node.js 22+ & npm
- A `GEMINI_API_KEY` (Google AI Studio) and optionally a `TAVILY_API_KEY` (without Tavily, retrieval still uses uploaded docs + Wikipedia fallback)

### 1. Backend Environment
```bash
cd ps01-verifier
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
# Edit .env and set GEMINI_API_KEY and TAVILY_API_KEY
```

Never commit `.env` — it is excluded by `.gitignore`.

### 2. Frontend Dependencies
```bash
cd frontend
npm install
```

### 3. Run the App
Start the FastAPI backend (port `8000`):
```bash
.venv/bin/uvicorn backend.api:app --host 127.0.0.1 --port 8000
```

In a second terminal, start the Vite React dashboard (port `5173`, proxies `/api` to `:8000`):
```bash
cd frontend
npm run dev -- --host 127.0.0.1 --port 5173
```

Open `http://127.0.0.1:5173` in your browser.

### 4. CLI Mode
```bash
.venv/bin/python -m backend.cli --text "Mount Everest is the highest mountain above sea level. 15% of 240 is 42."
.venv/bin/python -m backend.cli --input draft.txt --doc reference.pdf --verbose
```

### 5. Run Tests
```bash
.venv/bin/pytest -v          # 35 unit & API tests
cd frontend && npx tsc --noEmit && npm run build
```

### 6. Run Evaluation
`eval/dataset.jsonl` contains **60 draft claims** across every category (including 8 surprising-but-TRUE claims to test false positives), marked `"verified": false` so you can audit and edit labels before finalizing benchmark runs.

```bash
# Paced full 60-claim run (recommended on Free Tier's 15 RPM Flash-Lite cap)
.venv/bin/python -m eval.run --dataset eval/dataset.jsonl --max-rpm 12 --concurrency 1 --tag full60

# Balanced 22-item stratified subset across all categories
.venv/bin/python -m eval.run --dataset eval/dataset.jsonl --stratified 22 --max-rpm 12 --concurrency 1 --tag strat22
```

---

## Project Structure

```text
ps01-verifier/
├── AGENTS.md                 # Hard rules & engineering conventions
├── .env.example              # Keys, model names, thresholds, pricing rates
├── requirements.txt          # Minimal Python deps (no agent frameworks)
├── backend/
│   ├── config.py             # .env settings & unit pricing
│   ├── schemas.py            # Pydantic models & color mapping
│   ├── cache.py              # SQLite WAL cache + Human Review queue
│   ├── cost.py               # Latency, token, credit & USD tracker
│   ├── gemini_client.py      # Async google-genai wrapper (timeout + 429 retry)
│   ├── stages/
│   │   ├── extract.py        # Stage 1: Flash-Lite JSON extraction
│   │   ├── math_check.py     # Stage 2a: Safe AST evaluator
│   │   ├── citation_check.py # Stage 2b: Crossref, arXiv, SSRF-safe HTTP + title fetch
│   │   ├── retrieve.py       # Stage 3: BM25 -> Tavily basic -> Wikipedia
│   │   ├── verify.py         # Stage 4/5: Decisions API choice/noul + escalation
│   │   └── correct.py        # Stage 6: [eN]-only rewrite + 1-call verification
│   ├── pipeline.py           # Async event-streaming orchestrator
│   ├── cli.py                # CLI runner
│   └── api.py                # FastAPI + SSE + Review Queue API
├── eval/
│   ├── dataset.jsonl         # 60 draft labeled claims (verified=false)
│   ├── baseline.py           # Single Flash-Lite call, no retrieval
│   └── run.py                # Metrics runner vs baseline with RPM pacing
├── tests/                    # 35 unit & API tests
└── frontend/                 # React + TypeScript + Vite + Tailwind v4 UI
```

---

## AI Tools, Models & Libraries Declared

### Models & External APIs
- **Gemini 3.1 Flash-Lite (`gemini-3.1-flash-lite`)** — claim extraction (`extract.py`) and minimal flagged-sentence correction (`correct.py`), run via `models.generate_content` with `thinking_level="minimal"` and strict JSON schema (`$0.25` / 1M input, `$1.50` / 1M output incl. thinking tokens).
- **Gemini Decision 2 (`gemini-decision-2`)** — single-pass calibrated `choice` claim verification, `noul` internal contradiction confirmation, and single-call rewrite grounding verification via `/v1beta/decisions` (`$0.10` / 1M input, `$0.00` output / 0 output tokens).
- **Tavily Search API** — `search_depth="basic"` web retrieval (1 credit/unique query; default PAYG estimate `$0.008/credit`, configurable in `.env`).
- **Wikipedia API (`en.wikipedia.org/w/api.php`)** — free fallback retrieval.
- **Crossref API (`api.crossref.org`) & arXiv API (`export.arxiv.org`)** — deterministic citation verification.

### Libraries (No Agent Frameworks)
- **Backend:** `google-genai>=3.2` (`3.12.0` tested), `fastapi`, `uvicorn[standard]`, `python-multipart`, `httpx`, `pydantic>=2`, `python-dotenv`, `pypdf`, Python stdlib (`asyncio`, `ast`, `ipaddress`, `sqlite3`, `socket`), `pytest`, `pytest-asyncio`.
- **Frontend:** `react`, `vite` (`v8.4.6`), `typescript`, `tailwindcss` (`v4` via `@tailwindcss/vite`), `lucide-react`.

---

## Measured Results (Real Runs — Zero Mocked Metrics)

### 1. ~200-Word Mixed Paragraph CLI Test
Prompt combined accurate JWST facts, a wrong Apollo 11 date (`July 1972`), a math error (`15% of 240 is 42`), a fabricated DOI (`10.9999/fake-space-study-2099`), a surprising-TRUE fact (Oxford older than Aztecs), a valid NASA URL, and an opinion:
- **Total wall time:** **`9,458.4 ms` (`9.46s` — under the `<10s` target)**
  - `extract`: `2,605.7 ms`
  - `code_checks`: `210.6 ms`
  - `retrieve`: `939.6 ms`
  - `verify`: `888.3 ms`
  - `correct`: `4,738.9 ms`
- **Usage & cost:** `4,653 in / 1,718 out` Flash-Lite tokens, `6,907 in / 0 out` Decision 2 tokens, `8` Tavily credits across `12` claims (via query reuse), **`$0.068431`** total (`$0.064` Tavily + `$0.004431` Gemini).
- **Direct URL fix check (`https://science.nasa.gov/mission/webb/`):** After adding safe 16KB HTML `<title>`/`<meta description>` extraction and tier-2 priority for direct `http` checks, verified **`supported` (`conf=0.94`)** in **`4,118.6 ms`** with Stage 6 skipped (`correct: 0.0 ms`).

### 2. Endpoint Latency Tuning (`gemini-3.1-flash-lite`)
- `client.aio.interactions.create`: `4795, 1571, 821, 887, 940, 1082 ms` (plus burst 8s timeouts under concurrency).
- `client.aio.models.generate_content`: **`312, 360, 406, 281, 917, 203 ms`** (~4–15× faster). Switched `backend/gemini_client.py` to `generate_content`.

### 3. Live FastAPI SSE Test
`POST /api/verify/stream` on a 3-claim mixed input (factual true, math error, private unverifiable claim):
- **`4,196.5 ms`** total (`extract: 2264.2 ms`, `code_checks: 0.5 ms`, `retrieve: 876.4 ms`, `verify: 198.4 ms`, `correct: 801.8 ms`), `1` Tavily credit, `1` cache hit, **`$0.009105`**.

### 4. Full 60-Claim Evaluation (`eval/results/full60_20261228_123114.json`)
> **Dataset status:** Draft labels (`"verified": false`, 60/60 items).

| Metric | Pipeline (n=60) | Baseline (n=60) |
|---|---:|---:|
| Precision | 80.0% | 94.1% |
| Recall | 100.0% | 100.0% |
| F1-score | 88.9% | 97.0% |
| False-positive rate | 30.8% | 7.7% |
| Surprising-TRUE FPR | 37.5% (3/8) | 0.0% (0/8) |
| Opinion skip accuracy | 100.0% | 100.0% |
| Accuracy after correction | 71.7% | 95.0% |
| Citation validity | 57.6% (19/33) | 60.0% (3/5) |
| Latency p50 / p95 | 2.56s / 8.01s | 0.70s / 4.31s |
| Avg cost / response | $0.003488 | $0.000128 |
| Total cost | $0.209282 | $0.007657 |

> **Timeout note:** `12/60` pipeline calls (and `3/60` baseline calls) hit 8-second API timeouts on the Gemini Free Tier. Six of the 8 pipeline errors (`d01`, `d02`, `d03`, `d11`, `d13`, `d15`) were timeouts that safely fell back to `unverifiable`, leaving only **2 real classification misses** (`d18` marked `contradicted`, and `d51` marked `unsupported`).

**Automated test suite:** `35 passed` (`pytest -v`) · Frontend build: `0 errors` (`tsc --noEmit && vite build` in `547 ms`).

---

## Limitations

- **Gemini Free Tier RPM cap:** The tested API key is limited to **15 requests/minute** on `gemini-3.1-flash-lite`, which causes `429 RESOURCE_EXHAUSTED` or 8s timeouts under concurrent batch evaluation. Full 60-claim evals should be run paced (`--max-rpm 12`) or on a higher-quota tier.
- **Draft evaluation labels:** The 60 claims in `eval/dataset.jsonl` are draft claims (`verified: false`) weighted toward well-known public facts where a no-retrieval LLM baseline already scores well. Adding recent, obscure, or private-document-grounded claims after auditing the labels will better isolate retrieval gains.
- **20-claim cap:** Inputs yielding more than 20 atomic claims are truncated (with a user-visible warning) to bound latency and cost.
- **Regex math extraction:** `math_check.py` safely evaluates arithmetic, percentages, percentage change, and word-form sums/products/differences via AST, but multi-step word problems or symbolic equations fall back to retrieval + Decisions API.
- **Paywalls & bot checks:** Sites returning HTTP `401`/`403`/`429`, timeouts, or paywalls are conservatively marked `unverifiable` rather than `fabricated_citation`.
- **Decisions API alphabetical tie-break:** `choice` keys are sorted alphabetically (`contradicted`, `supported`, `unverifiable`, `unsupported`), so exact probability ties break to `contradicted`; the `<0.60` confidence gate catches ambiguous ties and escalates them to Human Review.
- **Cost dominance of web search:** On uncached inputs, Tavily credits (`$0.008`/credit PAYG) account for ~90%+ of per-request cost compared to Gemini tokens. Query deduplication and SQLite caching mitigate this heavily on repeated subjects.
- **Remote browser test caveat:** During Phase 4 UI testing inside the remote sandboxed browser, post-load button-triggered `fetch` calls returned `403` before reaching Vite/uvicorn, whereas initial load (`200 OK`, 0 console errors) and `curl` calls through Vite's proxy with matching `Host`/`Origin`/`Sec-Fetch-Site` headers returned `200 OK` and streamed live SSE cleanly.
