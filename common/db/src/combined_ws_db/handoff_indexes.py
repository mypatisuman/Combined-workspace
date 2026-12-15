"""MongoDB collection setup for versioned workflow handoffs."""

from typing import Any

from pymongo import ASCENDING, DESCENDING
from pymongo.database import Database
from pymongo.errors import CollectionInvalid

from combined_ws_db.json_schemas import COLLECTION_VALIDATORS


def ensure_handoff_collection(db: Database[dict[str, Any]]) -> None:
    validator = COLLECTION_VALIDATORS["handoffs"]
    if db.__class__.__module__.startswith("mongomock"):
        if "handoffs" not in db.list_collection_names():
            db.create_collection("handoffs")
    else:
        try:
            db.create_collection("handoffs", validator=validator)
        except CollectionInvalid:
            db.command("collMod", "handoffs", validator=validator)
    for field, suffix in (("destination_branch_id", "resume"), ("source_branch_id", "draft")):
        db["handoffs"].create_index(
            [
                ("workspace_id", ASCENDING), ("project_id", ASCENDING),
                (field, ASCENDING), ("state", ASCENDING), ("updated_at", DESCENDING),
            ],
            name=f"idx_handoffs_{suffix}",
        )
