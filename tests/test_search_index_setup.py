"""Search index setup distinguishes registration, readiness and migration."""

from unittest.mock import MagicMock

import pytest

from scripts.indexes.search_indexes import ensure_search_indexes, wait_for_search_indexes


def test_vector_index_dimension_mismatch_requires_migration() -> None:
    db = MagicMock()
    db["memory_embeddings"].list_search_indexes.return_value = [{
        "name": "memories_vector_idx",
        "latestDefinition": {"fields": [{"type": "vector", "path": "vector", "numDimensions": 4}]},
    }]
    with pytest.raises(ValueError, match="configured 1536 dimensions"):
        ensure_search_indexes(db, vector_dimensions=1536)
    db["memory_embeddings"].create_search_index.assert_not_called()


def test_index_readiness_requires_ready_and_queryable() -> None:
    db = MagicMock()
    db["memories"].list_search_indexes.return_value = [{"status": "BUILDING", "queryable": True}]
    with pytest.raises(TimeoutError, match="BUILDING"):
        wait_for_search_indexes(db, timeout=0)

    db["memories"].list_search_indexes.return_value = [{"status": "STALE", "queryable": True}]
    with pytest.raises(RuntimeError, match="STALE"):
        wait_for_search_indexes(db, timeout=0)

    db["memories"].list_search_indexes.return_value = [{"status": "READY", "queryable": True}]
    wait_for_search_indexes(db, timeout=0)
