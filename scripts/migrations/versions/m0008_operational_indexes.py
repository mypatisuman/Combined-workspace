"""Index cursor-based reconciliation and tenant-scoped artifact listings."""

from typing import Any

from pymongo import ASCENDING, DESCENDING
from pymongo.database import Database

VERSION = "0008"
NAME = "operational_indexes"


def upgrade(db: Database[dict[str, Any]]) -> None:
    db["memories"].create_index(
        [("approval_status", ASCENDING), ("_id", ASCENDING)],
        name="idx_memories_reconcile_cursor",
    )
    db["project_decisions"].create_index(
        [("status", ASCENDING), ("_id", ASCENDING)],
        name="idx_decisions_reconcile_cursor",
    )
    db["artifacts"].create_index(
        [
            ("workspace_id", ASCENDING),
            ("project_id", ASCENDING),
            ("branch_id", ASCENDING),
            ("status", ASCENDING),
            ("_id", DESCENDING),
        ],
        name="idx_artifact_scope_listing",
    )
