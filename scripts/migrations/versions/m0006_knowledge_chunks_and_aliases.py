"""Index source-linked summary windows, document chunks, and concept aliases."""

from typing import Any

from pymongo import ASCENDING
from pymongo.database import Database

VERSION = "0006"
NAME = "knowledge_chunks_and_aliases"


def upgrade(db: Database[dict[str, Any]]) -> None:
    identity = [("workspace_id", ASCENDING), ("project_id", ASCENDING)]
    db["knowledge_source_chunks"].create_index(
        [
            *identity,
            ("source_id", ASCENDING),
            ("kind", ASCENDING),
            ("branch_id", ASCENDING),
            ("start_at", ASCENDING),
        ],
        name="idx_knowledge_source_windows",
    )
    for field in ("alias", "canonical"):
        db["knowledge_graph_aliases"].create_index(
            [*identity, (f"{field}.node_id", ASCENDING)],
            name=f"idx_{field}_node",
        )
