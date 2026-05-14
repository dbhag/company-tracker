"""
Classifies whether a company is AI-native.

Primary method: keyword scoring against the company description + name.
Fallback (when ANTHROPIC_API_KEY is set): Claude API for borderline cases.
"""

import os
import re

AI_KEYWORDS_HIGH = [
    "large language model", "llm", "foundation model", "generative ai",
    "generative artificial intelligence", "gpt", "ai-native", "ai native",
    "llm-powered", "llm powered", "ai-powered", "ai powered",
    "transformer model", "diffusion model", "multimodal ai",
    "agentic", "ai agent", "ai agents", "rag pipeline", "vector database",
    "embedding model", "fine-tun", "prompt engineer",
]

AI_KEYWORDS_MEDIUM = [
    "artificial intelligence", "machine learning", "deep learning",
    "neural network", "natural language processing", "nlp",
    "computer vision", "speech recognition", "text-to-",
    "ai-driven", "ai-first", "ml model", "predictive ai",
    "intelligent automation", "autonomous ai",
]

# Standalone " ai" as a word (catches "Emerald AI", "raises for its AI platform", etc.)
_AI_WORD_RE = re.compile(r"\bai\b", re.I)

# These words reduce confidence when paired with low AI signal
NON_AI_SIGNALS = [
    "supply chain", "real estate", "insurance", "fintech",
    "healthcare platform", "logistics", "marketplace", "e-commerce",
]

THRESHOLD_DEFINITE = 2    # high-confidence keywords → always AI
THRESHOLD_MAYBE = 1       # medium keywords → borderline → ask Claude
THRESHOLD_NO = 0          # no keywords → not AI


def _keyword_score(text: str) -> tuple[int, int]:
    """Returns (high_score, medium_score) from keyword matching."""
    lower = text.lower()
    high = sum(1 for kw in AI_KEYWORDS_HIGH if kw in lower)
    medium = sum(1 for kw in AI_KEYWORDS_MEDIUM if kw in lower)
    # Standalone "AI" as a word counts as one medium signal
    if _AI_WORD_RE.search(lower):
        medium += 1
    return high, medium


def _claude_classify(name: str, description: str) -> bool:
    """Use Claude to classify borderline cases. Only called when API key is set."""
    try:
        import anthropic
    except ImportError:
        return False

    api_key = os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        return False

    client = anthropic.Anthropic(api_key=api_key)
    prompt = (
        f"Company name: {name}\n"
        f"Description: {description}\n\n"
        "Is this company AI-native? An AI-native company has AI as a core, "
        "central part of its product — not just AI features bolted on to a "
        "traditional product. Reply with only YES or NO."
    )

    msg = client.messages.create(
        model="claude-haiku-4-5-20251001",
        max_tokens=5,
        messages=[{"role": "user", "content": prompt}],
    )
    answer = msg.content[0].text.strip().upper()
    return answer.startswith("Y")


def classify(name: str, description: str) -> tuple[bool, float]:
    """
    Returns (is_ai_native, confidence_0_to_1).
    confidence reflects how certain we are.
    """
    text = f"{name} {description}"
    high, medium = _keyword_score(text)

    if high >= THRESHOLD_DEFINITE:
        return True, min(1.0, 0.5 + high * 0.15 + medium * 0.05)

    if high == 1 or medium >= 2:
        # Borderline — try Claude if available, else lean toward positive
        if os.getenv("ANTHROPIC_API_KEY"):
            result = _claude_classify(name, description)
            return result, 0.75
        return True, 0.55

    if medium == 1:
        # Weak signal — only call Claude if we have the key
        if os.getenv("ANTHROPIC_API_KEY"):
            result = _claude_classify(name, description)
            return result, 0.6
        return False, 0.4

    return False, 0.1
