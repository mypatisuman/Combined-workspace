"""Conservative deterministic matching for cited project evidence."""

import re

from combined_ws_rag.rag_engine.scope_resolver import extract_query_terms

_GENERIC = {
    "about", "add", "again", "any", "apply", "approach", "build", "can", "change", "choose", "chose",
    "continue", "could", "current", "decision", "did", "do", "does", "earlier", "explain", "find", "finish",
    "get", "give", "have", "how", "implement", "information", "know", "last", "make", "me", "memory", "move",
    "need", "new", "next", "one", "only", "other", "our", "part", "previous", "project", "remember", "same",
    "say", "saved", "should", "show", "status", "tell", "things", "time", "update", "use", "using", "want",
    "was", "way", "we", "what", "when", "where", "which", "who", "will", "work", "would",
}


def evidence_terms(text: str) -> set[str]:
    normalized = re.sub(r"[^\w\s]", " ", text.casefold())
    words = re.findall(r"[^\W_]{2,}", normalized)
    # Keep Unicode query support and share the standard English stopword policy.
    unicode_words = {word for word in words if not word.isascii()}
    return (unicode_words | set(extract_query_terms(" ".join(words)))) - _GENERIC


def evidence_match(terms: set[str], title: str, body: str) -> int:
    title_hits = terms & evidence_terms(title)
    body_hits = terms & evidence_terms(body)
    if not terms or len(title_hits | body_hits) < min(2, len(terms)):
        return 0
    return 2 * len(title_hits) + len(body_hits)
