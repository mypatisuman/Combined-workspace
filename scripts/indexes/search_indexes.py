"""MongoDB Search ($search) and Vector Search ($vectorSearch) index definitions.

Requires MongoDB Atlas or mongodb/mongodb-atlas-local (mongod + mongot).
Standard standalone `mongo` containers do NOT support create_search_index.
"""

from __future__ import annotations

import argparse
import os
import time
from dataclasses import dataclass
from typing import Any

from pymongo import MongoClient
from pymongo.database import Database
from pymongo.errors import OperationFailure
from pymongo.operations import SearchIndexModel


@dataclass(frozen=True)
class SearchIndexSpec:
    collection: str
    model: SearchIndexModel


def build_search_index_specs(vector_dimensions: int = 1536) -> list[SearchIndexSpec]:
    """Build declarative SearchIndexModel definitions with mandatory tenant pre-filters."""
    memories_vector = SearchIndexModel(
        name="memories_vector_idx",
        type="vectorSearch",
        definition={
            "fields": [
                {
                    "type": "vector",
                    "path": "vector",
                    "numDimensions": vector_dimensions,
                    "similarity": "cosine",
                },
                {"type": "filter", "path": "workspace_id"},
                {"type": "filter", "path": "project_id"},
                {"type": "filter", "path": "branch_id"},
                {"type": "filter", "path": "approval_status"},
                {"type": "filter", "path": "embedding_model_id"},
                {"type": "filter", "path": "embedding_version"},
                {"type": "filter", "path": "indexing_status"},
            ]
        },
    )

    memories_text = SearchIndexModel(
        name="memories_text_idx",
        type="search",
        definition={
            "mappings": {
                "dynamic": False,
                "fields": {
                    "workspace_id": {"type": "token"},
                    "project_id": {"type": "token"},
                    "branch_id": {"type": "token"},
                    "approval_status": {"type": "token"},
                    "category": {"type": "token"},
                    "scope": {"type": "token"},
                    "source_provider": {"type": "token"},
                    "title": {"type": "string"},
                    "content": {"type": "string"},
                    "tags": {"type": "string"},
                },
            }
        },
    )

    messages_text = SearchIndexModel(
        name="messages_text_idx",
        type="search",
        definition={
            "mappings": {
                "dynamic": False,
                "fields": {
                    "workspace_id": {"type": "token"},
                    "project_id": {"type": "token"},
                    "branch_id": {"type": "token"},
                    "conversation_id": {"type": "token"},
                    "provider": {"type": "token"},
                    "is_deleted": {"type": "boolean"},
                    "content": {"type": "string"},
                },
            }
        },
    )

    return [
        SearchIndexSpec(collection="memory_embeddings", model=memories_vector),
        SearchIndexSpec(collection="memories", model=memories_text),
        SearchIndexSpec(collection="messages", model=messages_text),
    ]


def ensure_search_indexes(db: Database[dict[str, Any]], *, vector_dimensions: int = 1536) -> list[str]:
    """Create missing MongoDB Search / Vector Search indexes idempotently."""
    created: list[str] = []
    for spec in build_search_index_specs(vector_dimensions=vector_dimensions):
        coll = db[spec.collection]
        existing = {idx.get("name"): idx for idx in coll.list_search_indexes()}
        index_name = spec.model.document["name"]
        if index_name in existing:
            if spec.collection == "memory_embeddings":
                definition = existing[index_name].get("latestDefinition") or {}
                dimensions = {
                    field.get("numDimensions")
                    for field in definition.get("fields", [])
                    if field.get("type") == "vector" and field.get("path") == "vector"
                }
                if dimensions != {vector_dimensions}:
                    raise ValueError(
                        f"{index_name} does not match the configured {vector_dimensions} dimensions. "
                        "Use a versioned index migration before switching embedding models."
                    )
            continue
        coll.create_search_index(spec.model)
        created.append(f"{spec.collection}.{index_name}")
    return created


def wait_for_search_indexes(db: Database[dict[str, Any]], timeout: float) -> None:
    """Require the current index version to be ready and queryable."""
    specs = build_search_index_specs()
    deadline = time.monotonic() + timeout
    while True:
        pending = []
        for spec in specs:
            name = spec.model.document["name"]
            row = next(iter(db[spec.collection].list_search_indexes(name)), {})
            status = row.get("status", "MISSING")
            if status in {"FAILED", "STALE", "DELETING", "DOES_NOT_EXIST"}:
                raise RuntimeError(f"{spec.collection}.{name} is {status}.")
            if status != "READY" or row.get("queryable") is not True:
                pending.append(f"{spec.collection}.{name} ({status})")
        if not pending:
            return
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Search indexes are not ready: " + ", ".join(pending))
        time.sleep(min(1.0, remaining))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wait-seconds", type=int, default=90, help="Set to zero to return after submission")
    args = parser.parse_args()
    if args.wait_seconds < 0:
        parser.error("--wait-seconds must be zero or positive")
    uri = os.getenv("MONGODB_URI", "mongodb://localhost:27017/?directConnection=true")
    db_name = os.getenv("MONGODB_DB_NAME", "combined_ws")
    dims = int(os.getenv("EMBEDDING_DIMENSIONS", "1536"))
    client: MongoClient[dict[str, Any]] = MongoClient(uri, serverSelectionTimeoutMS=5000)
    try:
        db = client[db_name]
        try:
            created = ensure_search_indexes(db, vector_dimensions=dims)
            print(f"Search indexes created: {created or 'none (already present)'}")
            if args.wait_seconds:
                wait_for_search_indexes(db, args.wait_seconds)
                print("Search indexes are ready and queryable.")
        except (ValueError, RuntimeError, TimeoutError) as exc:
            raise SystemExit(str(exc)) from exc
        except OperationFailure as exc:
            raise SystemExit(
                "MongoDB Search / Vector Search index creation failed. "
                "Ensure you are connected to MongoDB Atlas or mongodb/mongodb-atlas-local (mongot). "
                f"Detail: {exc}"
            ) from exc
    finally:
        client.close()


if __name__ == "__main__":
    main()
