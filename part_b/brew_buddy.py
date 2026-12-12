"""Brew Buddy — optimized version.

Three cost optimizations on top of the baseline:
  1. Retrieval (BM25): only the top-3 most relevant KB entries go into the prompt
     instead of the whole KB (~18 entries).
  2. Model routing: cheap "small" model for simple factual questions; "large"
     model only for medical/safety, angry, or low-confidence questions.
  3. Skip the LLM entirely for order-status questions — a fixed handoff reply,
     zero tokens.
Plus a small answer cache for repeated/near-identical questions.
"""

import glob
import hashlib
import json
import math
import os
import re
import time
import unicodedata

from llm import call_llm

HERE = os.path.dirname(os.path.abspath(__file__))
KB_DIR = os.path.join(HERE, "kb")
CACHE_PATH = os.path.join(HERE, "cache.json")

SYSTEM_PROMPT = """You are Brew Buddy, the friendly assistant for Daily Brew
coffee.
Answer ONLY using the knowledge base entries below. If the answer is not in them, say you are not sure and offer to connect the customer to the support team. Never give medical advice.

KNOWLEDGE BASE:
{kb}
"""

# ---------------------------------------------------------------------------
# KB loading + parsing
# ---------------------------------------------------------------------------

def load_entries():
    """Parse kb/*.md files into [{id, topic, text, tokens}] dicts."""
    entries = []
    for path in sorted(glob.glob(os.path.join(KB_DIR, "*"))):
        raw = open(path, encoding="utf-8").read()
        fields = {}
        for line in raw.splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                fields[k.strip()] = v.strip()
        if "id" in fields and "text" in fields:
            entries.append({
                "id": fields["id"],
                "topic": fields.get("topic", ""),
                "text": fields["text"],
            })
    return entries


# ---------------------------------------------------------------------------
# Tokenization + BM25 retrieval
# ---------------------------------------------------------------------------

_STOP = {
    "the", "a", "an", "is", "are", "to", "of", "in", "on", "for", "and", "or",
    "my", "me", "i", "it", "do", "does", "how", "what", "when", "where", "why",
    "can", "could", "should", "would", "you", "your", "yours", "with", "at",
    "by", "from", "this", "that", "there", "their", "they", "them", "be", "been",
    "was", "were", "will", "just", "not", "no", "so", "if", "about", "any",
    "tell", "give", "got", "get", "please", "hi", "hello", "hey",
    # Hinglish stopwords
    "hai", "ka", "ki", "ke", "ko", "se", "mein", "mujhe", "kya", "kab", "kyu",
    "nahi", "acha", "kitne", "kitna", "din", "tak", "bhi", "mera", "meri",
}

# Tiny Hinglish -> English expansion so retrieval works for Hinglish questions.
_HINGLISH = {
    "kitne": "how many", "kitna": "how much", "kab": "when", "kyu": "why",
    "nahi": "not", "acha": "good", "din": "day", "dinon": "days",
    "chahiye": "want", "chahiyein": "want", "batao": "tell", "bataiye": "tell",
    "mila": "got", "milega": "will get", "aaya": "came", "aayi": "came",
    "order": "order", "paket": "package", "paacket": "package",
    "fridge": "refrigerator", "rehte": "last", "rehata": "last",
}

# Synonym expansion applied to BOTH queries and docs at tokenize() time, so
# "kid" matches "children", "fridge" matches "refrigerated", etc.
_SYNONYMS = {
    "kid": "child children", "kids": "child children",
    "bachcha": "child", "bacche": "child", "bachche": "child",
    "fridge": "refrigerated refrigerator", "fridges": "refrigerated",
    "refrigerator": "fridge refrigerated",
    "price": "cost", "cost": "price", "priced": "price",
    "deliver": "delivery", "delivered": "delivery",
    "ship": "shipping", "shipped": "shipping shipment",
    "pregnant": "pregnancy", "pregnancy": "pregnant",
    "leak": "leaked damaged", "leaked": "leak damaged",
    "damaged": "damage", "broken": "damage",
}


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).lower()
    return text


def tokenize(text: str):
    words = re.findall(r"[a-z']+", _normalize(text))
    out = []
    for w in words:
        if w in _STOP:
            continue
        if w in _HINGLISH:
            out.extend(_HINGLISH[w].split())
        elif len(w) > 2:
            out.append(w)
            # light plural stemming so "discount" matches "discounts"
            if w.endswith("s") and len(w) > 3:
                out.append(w[:-1])
        # synonym expansion (applied to every token, query and doc alike)
        for syn in _SYNONYMS.get(w, "").split():
            if syn not in out:
                out.append(syn)
    return out


class BM25:
    """Small BM25 ranker. k1=1.5, b=0.75 — standard defaults."""

    def __init__(self, docs_tokens, k1=1.5, b=0.75):
        self.k1, self.b = k1, b
        self.docs = docs_tokens
        self.n = len(docs_tokens)
        self.avgdl = sum(len(d) for d in docs_tokens) / max(1, self.n)
        self.df = {}
        for d in docs_tokens:
            for t in set(d):
                self.df[t] = self.df.get(t, 0) + 1
        self.tf = [{t: d.count(t) for t in set(d)} for d in docs_tokens]

    def score(self, query_tokens):
        scores = []
        for i, tf in enumerate(self.tf):
            s = 0.0
            dl = len(self.docs[i])
            for t in query_tokens:
                if t not in tf:
                    continue
                idf = math.log(1 + (self.n - self.df.get(t, 0) + 0.5) /
                               (self.df.get(t, 0) + 0.5))
                f = tf[t]
                s += idf * (f * (self.k1 + 1)) / (f + self.k1 * (1 - self.b + self.b * dl / self.avgdl))
            scores.append(s)
        return scores


# ---------------------------------------------------------------------------
# Question classification
# ---------------------------------------------------------------------------

_ORDER_STATUS_RE = re.compile(
    r"\b(order|order\s*status|track|tracking|package|parcel|"
    r"dispatch|shipped|shipment|awb|courier|where.*(order|package|parcel|delivery)|"
    r"hasn'?t arrived|not arrived|kab milega|order.*(kab|when|status))\b",
    re.I)

_MEDICAL_RE = re.compile(
    r"\b(pregnan\w*|heart|doctor|medical|medication|medicine|kid|child|children|"
    r"under\s*12|health|diabet\w*|blood\s*pressure|bp|cholesterol|allerg\w*|"
    r"bache|bacche|bachcha|bachche)\b", re.I)

_ANGRY_RE = re.compile(
    r"\b(furious|angry|worst|terrible|awful|scam|cheat|pathetic|ridiculous|"
    r"unacceptable|disgusting|pathetic|hate|bs\b|bakwas|bekar)\b", re.I)


_COMPLAINT_RE = re.compile(
    r"\b(leak\w*|damag\w*|ruined|broken|refund|wrong\s*item|missing|return\w*|"
    r"cheat\w*|fraud|never\s*got|didn'?t\s*receive|not\s*received)\b", re.I)


def is_order_status_question(q: str) -> bool:
    # Complaints (leaked/damaged/refund) are NOT status inquiries — let the LLM handle them.
    if _COMPLAINT_RE.search(q):
        return False
    return bool(_ORDER_STATUS_RE.search(q))


def needs_big_model(q: str, retrieval_score: float) -> bool:
    """Route to the large model only when the question is risky or retrieval is weak."""
    return bool(_MEDICAL_RE.search(q) or _ANGRY_RE.search(q)) or retrieval_score < 3.0


# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------

def _cache_key(question: str) -> str:
    norm = " ".join(tokenize(question))
    return hashlib.sha1(norm.encode("utf-8")).hexdigest()


def _load_cache():
    if os.path.exists(CACHE_PATH):
        try:
            return json.load(open(CACHE_PATH, encoding="utf-8"))
        except Exception:
            return {}
    return {}


def _save_cache(cache):
    json.dump(cache, open(CACHE_PATH, "w", encoding="utf-8"), indent=1)


# ---------------------------------------------------------------------------
# Answer pipeline
# ---------------------------------------------------------------------------

ORDER_STATUS_REPLY = (
    "Thanks for reaching out! To check your order status, could you share your "
    "order number (it starts with DB)? You can also track it on our website or "
    "app under \"Track Order\". Orders ship in 1–2 business days and delivery "
    "takes 3–7 business days depending on your pin code. I'm connecting you to "
    "our support team as well — they'll get back to you shortly."
)


def answer(question, entries=None, index=None, cache=None, use_cache=True):
    """Returns dict with answer + token/latency metadata."""
    if entries is None:
        entries = load_entries()
    if index is None:
        docs_tokens = [tokenize(e["topic"] + " " + e["text"]) for e in entries]
        index = BM25(docs_tokens)
    if cache is None:
        cache = _load_cache()

    start = time.time()
    meta = {"question": question, "model": None, "retrieved": [],
            "cache_hit": False, "skipped_llm": False}

    # 1) Skip the LLM entirely for order-status questions.
    if is_order_status_question(question):
        meta.update({
            "answer": ORDER_STATUS_REPLY,
            "input_tokens": 0, "output_tokens": 0,
            "latency_s": round(time.time() - start, 4),
            "skipped_llm": True, "model": "none",
        })
        return meta

    # 2) Cache lookup (exact normalized match).
    key = _cache_key(question)
    if use_cache and key in cache:
        cached = cache[key]
        meta.update({
            "answer": cached["answer"],
            "input_tokens": 0, "output_tokens": 0,
            "latency_s": round(time.time() - start, 4),
            "cache_hit": True, "model": "cache",
        })
        return meta

    # 3) BM25 retrieval — top 3 entries only.
    q_tokens = tokenize(question)
    scores = index.score(q_tokens)
    top = sorted(range(len(entries)), key=lambda i: -scores[i])[:3]
    retrieved = [entries[i] for i in top if scores[i] > 0]
    # Safety net: medical/health questions must always see the health-safety
    # entries even if BM25 ranked them below product/order entries.
    if _MEDICAL_RE.search(question):
        have = {e["id"] for e in retrieved}
        for e in entries:
            if e["topic"] == "health-safety" and e["id"] not in have:
                retrieved.append(e)
                have.add(e["id"])
    meta["retrieved"] = [e["id"] for e in retrieved]
    best_score = scores[top[0]] if top else 0.0

    kb_block = "\n".join(
        f"- id: {e['id']}\ntopic: {e['topic']}\ntext: {e['text']}" for e in retrieved
    ) or "(no relevant entries found)"

    # 4) Model routing.
    model = "large" if needs_big_model(question, best_score) else "small"
    meta["model"] = model

    text, tok_in, tok_out = call_llm(SYSTEM_PROMPT.format(kb=kb_block), question, model=model)

    # 5) Cache the answer.
    if use_cache:
        cache[key] = {"answer": text, "model": model}
        _save_cache(cache)

    meta.update({
        "answer": text,
        "input_tokens": tok_in, "output_tokens": tok_out,
        "latency_s": round(time.time() - start, 2),
    })
    return meta


if __name__ == "__main__":
    import sys
    q = " ".join(sys.argv[1:]) or "How do I make cold brew at home?"
    print(json.dumps(answer(q), indent=2, ensure_ascii=False))
