"""Index claim reviews and initialize graph reconciliation state."""

from contextlib import suppress
from typing import Any

from pymongo import ASCENDING
from pymongo.database import Database
from pymongo.errors import CollectionInvalid

VERSION = "0005"
NAME = "knowledge_graph_review"


def upgrade(db: Database[dict[str, Any]]) -> None:
    db["knowledge_graph_reviews"].create_index(
        [
            ("workspace_id", ASCENDING),
            ("project_id", ASCENDING),
            ("branch_id", ASCENDING),
            ("status", ASCENDING),
        ],
        name="idx_graph_review_branch_status",
    )
    if "knowledge_graph_sync" not in db.list_collection_names():
        with suppress(CollectionInvalid):
            db.create_collection("knowledge_graph_sync")
