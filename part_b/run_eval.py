"""Run baseline.py and brew_buddy.py on eval/questions.txt, grade answers,
and print a comparison table + write results_*.json.

Grading: keyword heuristic from eval/keywords.json, overridable per-question
by hand-written eval/grades.json  {"1": true, "2": false, ...}
"""

import json
import os
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import baseline
import brew_buddy
from llm import PROVIDER, cost_inr

HERE = os.path.dirname(os.path.abspath(__file__))
EVAL_DIR = os.path.join(HERE, "eval")


def load_questions():
    path = os.path.join(EVAL_DIR, "questions.txt")
    return [q.strip() for q in open(path, encoding="utf-8") if q.strip()]


def grade_answer(idx, answer_text, keywords, overrides):
    """idx is 1-based question number."""
    key = str(idx)
    if key in overrides:
        return bool(overrides[key]), "manual"
    groups = keywords.get(key, [])
    low = answer_text.lower()
    ok = all(any(k.lower() in low for k in group) for group in groups)
    return ok, "heuristic"


def summarize(results, keywords, overrides):
    """Add grade + cost fields to each result; return aggregate stats."""
    total_in = total_out = 0
    latencies = []
    good = 0
    per_q = []
    for i, r in enumerate(results, start=1):
        model = r.get("model") or ("small" if PROVIDER == "mock" else "small")
        # baseline always uses the default (small) model
        cost = cost_inr("small" if "model" not in r or r.get("model") in (None, "small", "none", "cache") else r["model"],
                        r["input_tokens"], r["output_tokens"])
        ok, how = grade_answer(i, r["answer"], keywords, overrides)
        good += ok
        total_in += r["input_tokens"]
        total_out += r["output_tokens"]
        latencies.append(r["latency_s"])
        per_q.append({**r, "cost_inr": round(cost, 5), "good": ok, "graded_by": how})
    n = len(results)
    stats = {
        "n": n,
        "avg_input_tokens": round(total_in / n, 1),
        "avg_output_tokens": round(total_out / n, 1),
        "total_cost_inr": round(sum(p["cost_inr"] for p in per_q), 4),
        "cost_per_1000_inr": round(sum(p["cost_inr"] for p in per_q) / n * 1000, 2),
        "avg_latency_s": round(statistics.mean(latencies), 2),
        "good_answers": good,
    }
    return per_q, stats


def print_table(name, stats):
    print(f"\n=== {name} ===")
    print(f"  questions            : {stats['n']}")
    print(f"  avg input tokens     : {stats['avg_input_tokens']}")
    print(f"  avg output tokens    : {stats['avg_output_tokens']}")
    print(f"  est. cost / 1k q (₹) : {stats['cost_per_1000_inr']}")
    print(f"  avg latency (s)      : {stats['avg_latency_s']}")
    print(f"  good answers         : {stats['good_answers']}/{stats['n']}")


def main():
    questions = load_questions()
    keywords = json.load(open(os.path.join(EVAL_DIR, "keywords.json"), encoding="utf-8"))
    keywords.pop("_comment", None)
    grades_path = os.path.join(EVAL_DIR, "grades.json")
    overrides = json.load(open(grades_path, encoding="utf-8")) if os.path.exists(grades_path) else {}

    print(f"Provider: {PROVIDER}  |  {len(questions)} questions\n")

    print("Running baseline (whole KB every time)...")
    base_results = [baseline.answer(q) for q in questions]
    base_per_q, base_stats = summarize(base_results, keywords, overrides)

    print("Running brew_buddy (BM25 + routing + skip-LLM + cache)...")
    # fresh cache file for a clean measurement
    if os.path.exists(brew_buddy.CACHE_PATH):
        os.remove(brew_buddy.CACHE_PATH)
    opt_results = [brew_buddy.answer(q) for q in questions]
    opt_per_q, opt_stats = summarize(opt_results, keywords, overrides)

    json.dump(base_per_q, open(os.path.join(HERE, "results_baseline.json"), "w", encoding="utf-8"),
              indent=2, ensure_ascii=False)
    json.dump(opt_per_q, open(os.path.join(HERE, "results_brew_buddy.json"), "w", encoding="utf-8"),
              indent=2, ensure_ascii=False)

    print_table("BASELINE", base_stats)
    print_table("BREW BUDDY (optimized)", opt_stats)

    # savings
    if base_stats["cost_per_1000_inr"]:
        saving = 100 * (1 - opt_stats["cost_per_1000_inr"] / base_stats["cost_per_1000_inr"])
        print(f"\nCost reduction: {saving:.0f}%  |  "
              f"latency change: {opt_stats['avg_latency_s'] - base_stats['avg_latency_s']:+.2f}s")

    # per-question detail
    print("\nPer-question (optimized):")
    for i, r in enumerate(opt_per_q, 1):
        flag = "OK " if r["good"] else "BAD"
        print(f"  {i:2d}. [{flag}] model={r.get('model','?'):5s} "
              f"in={r['input_tokens']:5d} out={r['output_tokens']:4d} "
              f"retrieved={','.join(r.get('retrieved', [])) or '-'}  {r['question'][:60]}")

    print("\nWrote results_baseline.json and results_brew_buddy.json")
    print("Tip: hand-grade by editing eval/grades.json, then re-run.")


if __name__ == "__main__":
    main()
