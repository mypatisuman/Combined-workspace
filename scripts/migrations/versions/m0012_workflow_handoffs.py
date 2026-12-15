"""Index handoff discovery by destination and draft review by source."""

from typing import Any

from combined_ws_db.handoff_indexes import ensure_handoff_collection
from pymongo.database import Database

VERSION = "0012"
NAME = "workflow_handoffs"


def upgrade(db: Database[dict[str, Any]]) -> None:
    ensure_handoff_collection(db)
