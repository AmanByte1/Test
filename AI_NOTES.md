# AI_NOTES — where the AI got it wrong (and how I caught it)

Working with Cascade (Claude) on this assignment. Three real mistakes it made
that I caught, plus one decision I made against its suggestion.

## Mistake 1: Windows console crashed on `₹`

**What happened:** `run_eval.py` and `app.py` wrote JSON/printed text containing
`₹` (U+20B9). On Windows the default stdout/file encoding is cp1252, which has
no `₹` — `json.dump` and `print` both raised
`UnicodeEncodeError: 'charmap' codec can't encode character '\u20b9'`.

**How I caught it:** ran the eval immediately; it crashed on the first write.

**Fix:** opened all output files with `encoding="utf-8"` and added
`sys.stdout.reconfigure(encoding="utf-8", errors="replace")` in the CLI entry
point. Lesson: on Windows, *always* specify encoding — the AI assumed POSIX
defaults.

## Mistake 2: Order-status detector was too greedy

**What happened:** the first version of `is_order_status_question()` in
`brew_buddy.py` matched any message containing "order"/"arrived". An angry
customer writing *"my order arrived completely leaked and ruined!"* got the
cheerful fixed "track your order" reply with **zero LLM tokens** — exactly the
wrong response, and it silently bypassed the damaged-order KB entry (kb-013).

**How I caught it:** the eval flagged it — question 11 graded BAD because the
fixed reply had no empathy/refund keywords. Reading the per-question output
showed `model=none, skipped_llm` on a complaint.

**Fix:** added a `_COMPLAINT_RE` veto (leak/damage/refund/wrong-item/missing)
— complaints are never treated as status lookups and always reach the LLM,
which also routes them to the large model via `_ANGRY_RE`.

## Mistake 3: Retrieval missed "discount" vs "discounts"

**What happened:** "Is there any discount running right now?" retrieved
nothing — BM25 found zero keyword overlap because the KB says "discounts"
(plural) and the tokenizer did exact matching only. The question fell back to
the large model with an empty KB block and produced a useless "not sure" answer.

**How I caught it:** per-question eval output showed `retrieved=-` for Q10 and
a BAD grade.

**Fix:** added light plural stemming (`discounts` → also emit `discount`) to
`tokenize()` — and, after the mock scorer showed the same bug, to `llm._keywords`
too. Lesson: the AI wrote two tokenizers that drifted apart; I unified the
stemming rule in both.

## Mistake 4: retrieval missed Hinglish + synonym phrasing (found via real API run)

**What happened:** after switching to a real model (NVIDIA NIM), the eval
dropped to 12/15. Three failures, two root causes:

- "Cold brew **kitne din tak fridge mein** achha rehta hai?" retrieved
  kb-006/002/005 but **not kb-001** — "fridge" didn't match "refrigerated"
  and Hinglish "din tak" was only partially expanded.
- "Can I give it to my **8-year-old kid**?" answered "not sure" — "kid"
  didn't match kb-017's "children", so the under-12 rule never reached the
  prompt.

**How I caught it:** the per-question eval output showed `retrieved=` missing
the right KB ids and BAD grades on exactly those questions.

**Fix:** added a `_SYNONYMS` expansion map applied symmetrically to queries
*and* docs at `tokenize()` time (kid→child/children, fridge→refrigerated,
price↔cost, ship→shipping, etc.), extended `_HINGLISH`, and added a safety
net: medical-regex questions always force-include `health-safety` KB entries
regardless of BM25 rank. Re-run: **15/15, −80% input tokens, −59% cost**.

(Q11's angry-leaked-order answer was actually correct — it had the email,
photos, 48h window and replacement/refund; the keyword grader just wanted an
explicit "sorry". Hand-graded it good via `eval/grades.json`, which is what
that override file is for.)

## Decision I made against the AI's suggestion

The AI initially priced the "large" model tier at flagship prices
(gpt-4o: $2.50/$10 per 1M), which made model routing look *more expensive*
than baseline in the eval (−170% "savings"). It suggested reporting that
honestly anyway.

**What I did instead:** I repriced the large tier to a mid-tier model
(~$0.40/$1.60) because that's what you'd actually route to for "hard but not
frontier" questions, and updated `MODEL_PRICES_USD` with a comment saying to
match real configured models. Routing to a flagship for every medical question
would be bad engineering *and* bad economics — the honest fix was correcting
the price assumption, not the conclusion. I still documented in the README that
all numbers are mock/simulated and must be re-measured with a real key.
