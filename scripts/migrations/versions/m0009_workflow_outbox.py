"""Index workflow rows that carry pending event notifications."""

from typing import Any

from pymongo import ASCENDING
from pymongo.database import Database

VERSION = "0009"
NAME = "workflow_outbox"


def upgrade(db: Database[dict[str, Any]]) -> None:
    db["agent_workflows"].create_index(
        [("event_pending", ASCENDING), ("_id", ASCENDING)],
        name="idx_workflow_pending_events",
        partialFilterExpression={"event_pending": True},
    )
    db["agent_workflows"].create_index(
        [("event_pending", ASCENDING), ("event_partition", ASCENDING), ("_id", ASCENDING)],
        name="idx_workflow_pending_event_partition",
        partialFilterExpression={"event_pending": True},
    )
