"""Content normalization, sensitive-data redaction, hashing, and similarity helpers."""

from __future__ import annotations

import hashlib
import math
import re
import unicodedata
from collections.abc import Sequence

_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "PRIVATE_KEY",
        re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"),
    ),
    ("OPENAI_KEY", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}\b")),
    ("ANTHROPIC_KEY", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{16,}\b")),
    ("GOOGLE_API_KEY", re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b")),
    ("AWS_ACCESS_KEY", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("BEARER_TOKEN", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{16,}")),
)


def normalize_content(text: str) -> str:
    """Apply Unicode NFKC and line-ending/whitespace normalization."""
    nfkc = unicodedata.normalize("NFKC", text)
    unified_newlines = nfkc.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in unified_newlines.split("\n")]
    return "\n".join(lines).strip()


def redact_sensitive_content(text: str) -> tuple[str, int]:
    """Redact common API keys, bearer tokens, and private keys before storage/extraction."""
    redacted = text
    total_hits = 0
    for label, pattern in _SECRET_PATTERNS:
        redacted, count = pattern.subn(f"[REDACTED:{label}]", redacted)
        total_hits += count
    return redacted, total_hits


def compute_content_hash(normalized_text: str) -> str:
    """Compute canonical SHA-256 hex digest of normalized lowercase whitespace-collapsed text."""
    canonical = re.sub(r"\s+", " ", normalized_text.strip().lower())
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def cosine_similarity(vec_a: Sequence[float], vec_b: Sequence[float]) -> float:
    """Compute cosine similarity safely; returns 0.0 on mismatched or zero-norm vectors."""
    if not vec_a or len(vec_a) != len(vec_b):
        return 0.0
    dot = sum(a * b for a, b in zip(vec_a, vec_b, strict=True))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)
