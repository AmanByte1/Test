"""LLM provider abstraction for Brew Buddy.

Default: deterministic MOCK provider — no API key needed, produces plausible
answers and realistic token estimates (chars/4) so the eval harness runs offline.

Real provider: set LLM_PROVIDER=openai (or openai_compat) + keys in .env.
Uses only the stdlib (urllib) — no pip installs required.
"""

import json
import os
import re
import urllib.request

# --- config -----------------------------------------------------------------

def _load_dotenv():
    env_path = os.path.join(os.path.dirname(__file__), "..", ".env")
    if not os.path.exists(env_path):
        return
    for line in open(env_path, encoding="utf-8"):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())

_load_dotenv()

PROVIDER = os.environ.get("LLM_PROVIDER", "mock")  # mock | openai | openai_compat

MODEL_NAMES = {
    "small": os.environ.get("OPENAI_MODEL_SMALL", "gpt-4o-mini"),
    "large": os.environ.get("OPENAI_MODEL_LARGE", "gpt-4o"),
}
if PROVIDER == "openai_compat":
    BASE_URL = os.environ.get("OPENAI_COMPAT_BASE_URL", "").rstrip("/")
    API_KEY = os.environ.get("OPENAI_COMPAT_API_KEY", "")
    MODEL_NAMES = {
        "small": os.environ.get("OPENAI_COMPAT_MODEL_SMALL", "llama-3.1-8b-instant"),
        "large": os.environ.get("OPENAI_COMPAT_MODEL_LARGE", "llama-3.3-70b-versatile"),
    }
else:
    BASE_URL = "https://api.openai.com/v1"
    API_KEY = os.environ.get("OPENAI_API_KEY", "")

# USD per 1M tokens (input, output).
# "small" ~ gpt-4o-mini class, "large" ~ mid-tier (gpt-4.1-mini / gemini-flash class).
# Adjust these to match whichever real models you configure in .env.
MODEL_PRICES_USD = {
    "small": (0.15, 0.60),
    "large": (0.40, 1.60),
}
MOCK_PRICES_USD = {"small": MODEL_PRICES_USD["small"], "large": MODEL_PRICES_USD["large"]}

USD_INR = 83.0


def estimate_tokens(text: str) -> int:
    """Rough chars/4 token estimate — only used by the mock provider."""
    return max(1, len(text) // 4)


# --- mock provider ----------------------------------------------------------

_STOP = {
    "the", "a", "an", "is", "are", "to", "of", "in", "on", "for", "and", "or",
    "my", "me", "i", "it", "do", "does", "how", "what", "when", "where", "why",
    "can", "could", "should", "would", "you", "your", "yours", "with", "at",
    "by", "from", "this", "that", "there", "their", "they", "them", "be", "been",
    "was", "were", "will", "just", "not", "no", "so", "if", "about", "any",
    "kitne", "kitna", "hai", "ka", "ki", "ke", "ko", "se", "mein", "mujhe",
    "kya", "kab", "kyu", "nahi", "acha", "din", "tak", "bhi",
}


def _keywords(text: str):
    words = re.findall(r"[a-zA-Z']+", text.lower())
    out = set()
    for w in words:
        if len(w) <= 2 or w in _STOP:
            continue
        out.add(w)
        if w.endswith("s") and len(w) > 3:
            out.add(w[:-1])  # light plural stem, matches brew_buddy.tokenize
    return out


def _parse_kb_entries(system_prompt: str):
    """Extract (id, topic, text) entries embedded in the system prompt."""
    entries = []
    # Entries look like: id: kb-001\ntopic: storage\ntext: ...
    for m in re.finditer(r"id:\s*(kb-\d+)\s*\ntopic:\s*(\S+)\s*\ntext:\s*(.*?)(?=\nid:\s*kb-|\Z)",
                         system_prompt, re.S):
        entries.append({"id": m.group(1), "topic": m.group(2), "text": " ".join(m.group(3).split())})
    return entries


def _mock_answer(system: str, user: str, size: str) -> str:
    entries = _parse_kb_entries(system)
    q_words = _keywords(user)
    scored = []
    for e in entries:
        e_words = _keywords(e["topic"] + " " + e["text"])
        overlap = len(q_words & e_words)
        # small boost if the question shares rare words with the entry
        scored.append((overlap, e))
    scored.sort(key=lambda x: -x[0])
    best_score, best = scored[0] if scored else (0, None)

    if best is None or best_score < 1:
        return ("Hmm, I'm not sure about that one — I don't want to guess and give you "
                "wrong info. Let me connect you with our support team who can help.")

    # Compose an answer from the best entry (mock "generation").
    text = best["text"]
    if size == "large":
        # bigger model = slightly more verbose, adds a friendly follow-up
        return (f"Great question! {text} Is there anything else about this I can help "
                f"you with?")
    return text


def _mock_call(system: str, user: str, model: str = "small"):
    answer = _mock_answer(system, user, model)
    tok_in = estimate_tokens(system) + estimate_tokens(user)
    tok_out = estimate_tokens(answer)
    return answer, tok_in, tok_out


# --- real provider (OpenAI-compatible) ---------------------------------------

def _real_call(system: str, user: str, model: str = "small"):
    if not API_KEY:
        raise RuntimeError(f"LLM_PROVIDER={PROVIDER} but no API key set. "
                           "Copy .env.example to .env and add your key.")
    model_name = MODEL_NAMES.get(model, MODEL_NAMES["small"])
    payload = {
        "model": model_name,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": 0.3,
    }
    req = urllib.request.Request(
        f"{BASE_URL}/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {API_KEY}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=int(os.environ.get("LLM_TIMEOUT", "300"))) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    text = data["choices"][0]["message"]["content"].strip()
    usage = data.get("usage", {})
    return text, usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0)


# --- public API --------------------------------------------------------------

def call_llm(system: str, user: str, model: str = "small"):
    """Returns (answer_text, input_tokens, output_tokens).

    model: "small" (cheap) or "large" (strong). With the mock provider both
    work offline; with a real provider they map to MODEL_NAMES.
    """
    if PROVIDER == "mock":
        return _mock_call(system, user, model)
    return _real_call(system, user, model)


def prices_for(model: str):
    """(usd_per_1m_input, usd_per_1m_output) for cost estimates."""
    return MOCK_PRICES_USD.get(model, MODEL_PRICES_USD["small"])


def cost_inr(model: str, tok_in: int, tok_out: int) -> float:
    p_in, p_out = prices_for(model)
    usd = (tok_in * p_in + tok_out * p_out) / 1_000_000
    return usd * USD_INR
