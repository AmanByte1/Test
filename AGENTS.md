# AGENTS.md — Daily Brew Take-home Assignment

Context for AI coding tools working in this repo.

## What this is
A take-home assignment for a tech-intern role. Brand: "Daily Brew", a D2C coffee company.

## Structure
- `part_b/` — Brew Buddy assistant cost-optimization (MANDATORY part of the assignment)
  - `kb/` — knowledge base entries, one file per entry (`kb-NNN-*.md`)
  - `eval/` — `questions.txt` (15 eval questions) and `expected.md` (what a good answer contains)
  - `baseline.py` — naive starter: sends the WHOLE kb to the LLM every time
  - `brew_buddy.py` — optimized version: BM25 retrieval + model routing + skip-LLM + cache
  - `llm.py` — provider abstraction. `.env` is configured for NVIDIA NIM
    (`openai_compat` → integrate.api.nvidia.com, nemotron-3.5-bolt-e4b).
    Set `LLM_PROVIDER=mock` or remove `.env` for the offline mock; see
    `.env.example` for Ollama/other OpenAI-compatible setups.
  - `run_eval.py` — runs baseline and optimized on the eval set, writes `results_*.json`
- `part_c/` — "Where is my order?" support tool
  - `data/orders.csv`, `data/tickets.csv` — source data (~1000 orders generated)
  - `scripts/generate_data.py` — grows the 4 sample orders to ~1000 realistic rows
  - `app.py` — CLI + stdlib web UI. Loads CSVs into SQLite (`orders.db`) with indexes.
- `part_a/` — product page template + offer banner (plain HTML/CSS/JS, content from JSON)

## How to run
- Python 3.10+, no third-party deps required (stdlib only).
- Part B eval: `python part_b/run_eval.py` (uses NVIDIA NIM via .env; needs internet)
- Part C: `python part_c/scripts/generate_data.py` then `python part_c/app.py`
  (CLI) or `python part_c/app.py --web` for the web UI on http://localhost:8000
- Part A: open `part_a/index.html` directly in a browser.

## Conventions / rules
- Keep API keys out of the repo — use `.env` (see `.env.example`).
- Python: stdlib only unless necessary; keep it runnable with zero installs.
- Do NOT modify `baseline.py`'s logic — it is the comparison baseline. `llm.py` is shared.
- Token counts must come from real provider usage when a real provider is used;
  the mock provider estimates tokens as chars/4 and labels results as simulated.
- All user-facing copy for Daily Brew is English; support Hinglish questions gracefully.
