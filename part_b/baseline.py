# baseline.py: the naive version. Sends the WHOLE knowledge base every time.
# Do not change the logic — this is the comparison baseline for run_eval.py.
# The only adaptation vs. the PDF starter: call_llm lives in llm.py so we can
# swap mock/real providers via .env.

import glob
import os
import time
import json

from llm import call_llm

KB_DIR = os.path.join(os.path.dirname(__file__), "kb")


def load_kb():
    text = ""
    for path in sorted(glob.glob(os.path.join(KB_DIR, "*"))):
        text += open(path, encoding="utf-8").read() + "\n"
    return text


SYSTEM_PROMPT = """You are Brew Buddy, the friendly assistant for Daily Brew
coffee.
Answer ONLY using the knowledge base below. If the answer is not in it, say you are not sure and offer to connect the customer to the support team. Never give medical advice.

KNOWLEDGE BASE:
{kb}
"""


def answer(question):
    kb = load_kb()
    start = time.time()
    text, tok_in, tok_out = call_llm(SYSTEM_PROMPT.format(kb=kb), question)
    return {"question": question, "answer": text,
            "input_tokens": tok_in, "output_tokens": tok_out,
            "latency_s": round(time.time() - start, 2)}


if __name__ == "__main__":
    qpath = os.path.join(os.path.dirname(__file__), "eval", "questions.txt")
    questions = [q.strip() for q in open(qpath, encoding="utf-8") if q.strip()]
    results = [answer(q) for q in questions]
    out = os.path.join(os.path.dirname(__file__), "results_baseline.json")
    json.dump(results, open(out, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
    print("done:", len(results), "questions")
