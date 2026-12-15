"""Memory ingestion, consolidation, governance, and sync job services."""

from combined_ws_memory.consent import ConsentGuard, ConsentRequiredError
from combined_ws_memory.consolidation import IndexUpdater, MemoryConsolidationEngine
from combined_ws_memory.governance import MemoryGovernanceService
from combined_ws_memory.ingestion import MemoryIngestionService
from combined_ws_memory.normalizer import (
    compute_content_hash,
    cosine_similarity,
    normalize_content,
    redact_sensitive_content,
)
from combined_ws_memory.sync_runner import ExtractionJobProcessor

__all__ = [
    "ConsentGuard",
    "ConsentRequiredError",
    "ExtractionJobProcessor",
    "IndexUpdater",
    "MemoryConsolidationEngine",
    "MemoryGovernanceService",
    "MemoryIngestionService",
    "compute_content_hash",
    "cosine_similarity",
    "normalize_content",
    "redact_sensitive_content",
]
