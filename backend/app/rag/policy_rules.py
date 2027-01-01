"""Shared constants for the synthetic policy corpus and the two hybrid templates.

The values here must match the facts written in every language of the synthetic
policy documents; ``tests/test_rag_policy.py`` enforces that agreement.
"""
from __future__ import annotations

# Retrieval runtime settings (E5 only; BM25/hybrid remain comparison experiments).
TOP_K = 4
# Deliberately low: retrieval scores only discard chunks that are clearly unrelated.
# Answerability is decided separately (LLM judge, or a conservative offline check).
MIN_CHUNK_SCORE = 0.70

FREE_SHIPPING_THRESHOLD_USD = 99
REFUND_PROCESSING_SLA_HOURS = 24

HYBRID_TYPES = ("free_shipping_threshold", "refund_processing_sla")

HYBRID_POLICY_TARGETS: dict[str, dict[str, str]] = {
    "free_shipping_threshold": {"policy_key": "shipping", "section_id": "free-shipping"},
    "refund_processing_sla": {"policy_key": "refunds", "section_id": "processing-time"},
}

# Offline (no-LLM) policy answering is deliberately conservative: an extractive answer is
# only returned when the same-language retrieved chunk covers enough of the question's
# content words. Otherwise the copilot abstains. This is a lexical answerability guard,
# not a retrieval-score threshold; cross-lingual questions are left to LLM mode.
OFFLINE_MIN_LEXICAL_COVERAGE = 0.5
OFFLINE_MIN_MATCHED_TOKENS = 2

# Stopwords removed before measuring lexical coverage (English + Persian). The lists are
# intentionally modest: question words and glue words only, never topic nouns.
EN_STOPWORDS = frozenset(
    {
        "a", "an", "the", "and", "or", "but", "if", "then", "so", "such", "of", "to",
        "in", "on", "at", "by", "for", "from", "with", "without", "into", "onto", "over",
        "under", "between", "during", "within", "after", "before", "about", "against",
        "per", "as", "than", "is", "are", "was", "were", "be", "been", "being", "am",
        "do", "does", "did", "done", "can", "could", "may", "might", "will", "would",
        "shall", "should", "must", "have", "has", "had", "i", "me", "my", "mine", "we",
        "us", "our", "you", "your", "he", "she", "it", "its", "they", "them", "their",
        "this", "that", "these", "those", "there", "here", "what", "which", "who",
        "whom", "whose", "when", "where", "why", "how", "not", "no", "yes", "any",
        "some", "all", "each", "every", "other", "more", "most", "much", "many", "long",
        "please", "tell", "know", "need", "want", "get", "also", "just", "only", "still",
        "yet", "ever", "take", "is", "s", "t",
    }
)

FA_STOPWORDS = frozenset(
    {
        "و", "یا", "در", "به", "از", "که", "چه", "چی", "را", "با", "برای", "بر", "تا",
        "این", "آن", "یک", "هر", "اگر", "اما", "ولی", "هم", "نیز", "است", "هست", "بود",
        "باشد", "شد", "شود", "شوند", "شده", "می", "توانم", "توان", "تواند", "کنم",
        "کند", "کنند", "کنیم", "باید", "آیا", "من", "ما", "شما", "او", "آنها", "خود",
        "چقدر", "چند", "کدام", "کجا", "کی", "چگونه", "چطور", "وقتی", "بعد", "قبل",
        "روی", "زیر", "بین", "طی", "درون", "بدون", "همراه", "لطفا", "بگو", "بگویید",
        "دارید", "دارد", "دارم", "دهید", "دهد", "دهیم", "دهند", "کرد", "شوم", "شوید",
        "نیست", "نیستند", "صورت", "طور", "مورد", "حدود", "فقط", "بیشتر", "کمتر",
        "همه", "سایر", "دیگر", "انجام",
    }
)


def content_tokens(text: str) -> list[str]:
    """Lowercased topic tokens of a question, with question/glue stopwords removed."""
    from app.rag.text import tokenize

    out: list[str] = []
    for token in tokenize(text):
        if token in EN_STOPWORDS or token in FA_STOPWORDS:
            continue
        out.append(token)
    return out


def lexical_coverage(question: str, document: str) -> tuple[float, int, int]:
    """Return ``(coverage, matched_tokens, question_tokens)`` for the offline guard.

    ``document`` is compared as a plain token set; coverage is the share of unique
    question content tokens that appear somewhere in the document metadata/text. A
    Persian question token ending in the enclitic ``ی`` (e.g. ``روشی``) also matches
    its bare form (``روش``), which keeps the lexical guard tolerant of that very common
    suffix without any stemming library.
    """
    from app.rag.text import tokenize

    wanted = set(content_tokens(question))
    if not wanted:
        return 0.0, 0, 0
    doc_tokens = set(tokenize(document))
    matched = set()
    for token in wanted:
        if token in doc_tokens:
            matched.add(token)
        elif len(token) > 3 and token.endswith("ی") and token[:-1] in doc_tokens:
            matched.add(token)
    return len(matched) / len(wanted), len(matched), len(wanted)
