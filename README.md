# Daily Brew — Tech Intern Take-home

Submission for the Daily Brew take-home assignment. Three parts:

| Part | What | Status |
|------|------|--------|
| **B (mandatory)** | Make the "Brew Buddy" AI assistant cheaper without hurting answer quality — proven with numbers | ✅ `part_b/` |
| **C** | "Where is my order?" internal tool for the support team | ✅ `part_c/` |
| **A** | Product page template + offer banner (JSON-driven) | ✅ `part_a/` |

Python 3.10+, **stdlib only** — no `pip install` needed.

---

## Run it in under 5 minutes

```bash
# Part B — eval harness
# .env is pre-configured for NVIDIA NIM (needs internet, no local server).
cd part_b
python run_eval.py
# Alternatives: local Ollama (see .env.example comments) or offline mock
# (set LLM_PROVIDER=mock or remove .env)

# Part C — support tool
cd ../part_c
python scripts/generate_data.py   # once: grows orders.csv to ~1000 rows
python app.py search 9876500011    # CLI: orders for a customer, newest first
python app.py replies              # open tickets + suggested replies
python app.py flags                # stale shipments + multi-ticket customers
python app.py --web                # web UI → http://localhost:8000

# Part A — product page (needs any static server because of fetch())
cd ../part_a
python -m http.server 5500
# open http://localhost:5500            → Classic Cold Brew
# open http://localhost:5500/?product=hazelnut  → second product, same template
```

### Using a real LLM for Part B

Copy `.env.example` → `.env` and set `LLM_PROVIDER` + keys (OpenAI or any
OpenAI-compatible endpoint: Groq, Gemini, etc.). Then re-run `python run_eval.py`
— token counts will come from the provider's real `usage` field instead of the
mock's chars/4 estimate.

---

## Part B — results

15-question eval set (`part_b/eval/questions.txt`), graded against
`eval/expected.md` via keyword heuristics (`eval/keywords.json`), hand-overridable
in `eval/grades.json`.

Optimizations implemented (all four suggested ones):

1. **Retrieval** — BM25 over the 18 KB entries; only top-3 go into the prompt.
2. **Model routing** — cheap "small" model for simple questions; "large" only for
   medical/safety, angry, or low-confidence retrieval.
3. **Skip the LLM** — order-status questions get a fixed handoff reply, 0 tokens.
4. **Caching** — answers cached by normalized question (`cache.json`).

### Measured results (real run — NVIDIA NIM API)

Provider: NVIDIA NIM (`openai_compat` → `integrate.api.nvidia.com/v1`),
model = `nvidia/nemotron-3.5-bolt-e4b` for both tiers. Token counts are real
`usage` values from the API.

| Version | Avg input tokens | Avg output tokens | Est. cost / 1k q (₹) | Avg latency (s) | Good answers |
|---|---|---|---|---|---|
| Baseline | 1090.7 | 43.0 | 15.72 | 0.84 | 15/15 |
| Brew Buddy | **208.4** | 27.7 | **6.20** | 0.81 | **15/15** |

- **Input tokens: −81%** — whole KB (~1,090 tokens) vs. top-3 retrieved
  entries (~208 tokens) per question.
- **Cost: −61%** per 1,000 questions, with *equal* answer quality (15/15).
- **Zero-token paths**: 2 order-status questions skipped the LLM entirely;
  cache hits also cost 0 tokens.
- Cost formula: `(in×price_in + out×price_out)/1M × ₹83`. Prices in
  `llm.py` assume small≈gpt-4o-mini, large≈mid-tier — swap in NVIDIA's
  actual per-token pricing if you want exact ₹ (NIM is currently free-tier
  for many models, so real spend may be ₹0).

Earlier sanity runs: local Ollama (phi4-mini/llama3) gave the same −81%
input-token reduction at 15/15 — the savings are provider-independent.

### Bonus: launching in Dubai

Make the KB and prompts **locale-aware instead of copy-pasted**: tag each KB
entry (and the system prompt) with a `locale`/`region` field (`in-en`, `ae-en`,
`ae-ar`), load only entries matching the customer's region+language at startup
(or filter in retrieval), and put region-specific facts (delivery times, currency,
return policy) in a small per-region config the prompt template reads. Retrieval
already scores per-entry, so adding `region` as a hard filter or a BM25 field is a
few lines — no duplication of shared entries like brewing/storage.

---

## Part C — "Where is my order?" tool

- `scripts/generate_data.py` grows the 4 sample orders to **1,000 rows**
  (deterministic seed) + ~30 tickets.
- `app.py` loads CSVs into **SQLite** (`orders.db`) with indexes on
  `customer_phone`, `awb`, `status`, `created_at` — lookups are indexed, not scans.
- **Search** by phone / order ID / AWB → all of that customer's orders, newest first.
- **Suggested replies** per ticket based on the customer's latest order status
  (packed / shipped / out_for_delivery / delivered / returned / cancelled),
  editable before sending in the web UI ("Send & resolve" stores the edited reply).
- **Flags**: orders shipped >7 days ago still not delivered; customers with >1
  open ticket.
- CLI + zero-dependency web UI (`python app.py --web`).

### Would search still be fast at 1 lakh orders?

Yes. SQLite with an index on `customer_phone`/`awb`/`order_id` does a B-tree
lookup — O(log n), single-digit ms even at 10⁷ rows. The current queries already
hit those indexes. If it ever got slow, the next step would be covering indexes
or moving hot lookups to a real DB (Postgres) — but 1 lakh rows is trivial for
SQLite. The one thing I'd fix first: `stale_shipments` filters on `created_at`
because we don't store a `shipped_at` timestamp — adding that column + index
would make the flags query exact and fast at any scale.

---

## Part A — product page template

`part_a/` is plain HTML/CSS/JS. **All product content comes from JSON**
(`data/product-*.json`) — `app.js` renders price, MRP, benefits, ingredients,
how-to-serve, FAQs and reviews. Proof it generalises: `?product=hazelnut` renders
a completely different product from a second JSON file with zero code changes.

The offer banner (`data/offer.json`) has `start_date`/`end_date`; `app.js`
compares against today and **hides the banner automatically** outside the window.
Mobile-first CSS (375 px tested layout), single column, large tap targets.

**Safe release on a live store (bonus):** ship the template behind a feature
flag / draft product in the CMS, render it on a staging URL or a `% of traffic`
split, verify price/JSON schema with a JSON-schema check in CI, and keep the
previous template one deploy away — rollback is just flipping the flag off.
Banner changes are config-only, so promos can be scheduled without a deploy.

---

## Repo layout

```
part_b/           Brew Buddy optimization (mandatory)
  kb/             18 knowledge-base entries
  eval/           questions.txt, expected.md, keywords.json, grades.json
  baseline.py     naive starter (whole KB every call)
  brew_buddy.py   BM25 retrieval + routing + skip-LLM + cache
  llm.py          provider abstraction (mock default, OpenAI-compatible real)
  run_eval.py     baseline vs optimized harness
part_c/           support tool
  data/           orders.csv (1000 rows), tickets.csv
  scripts/        generate_data.py
  app.py          SQLite + CLI + web UI
part_a/           product page template + offer banner
ai-logs/          AI session transcripts (export yours here)
AGENTS.md         instructions/context for AI coding tools
AI_NOTES.md       where the AI went wrong + one decision I overrode
.env.example      LLM provider config template
```

## What I'd do with another week

- Re-run Part B against a real provider and tune the routing threshold +
  retrieval top-k on a bigger eval set (50+ questions, LLM-as-judge).
- Add semantic (embedding) retrieval as a fallback when BM25 score is low.
- Part C: add a `shipped_at` timestamp, CSV import endpoint, and role-based
  access for the support team.
- Part A: add a JSON-schema validator + snapshot tests so a bad product JSON
  can't break the page in production.
