"""Index durable workflows and their lease state."""

from typing import Any

from pymongo import ASCENDING
from pymongo.database import Database

VERSION = "0007"
NAME = "agent_workflows"


def upgrade(db: Database[dict[str, Any]]) -> None:
    db["agent_workflows"].create_index(
        [
            ("workspace_id", ASCENDING),
            ("project_id", ASCENDING),
            ("branch_id", ASCENDING),
            ("actor_user_id", ASCENDING),
            ("status", ASCENDING),
        ],
        name="idx_agent_workflow_owner_status",
    )
    db["agent_workflows"].create_index(
        [("status", ASCENDING), ("lease_until", ASCENDING), ("last_attempt_at", ASCENDING)],
        name="idx_agent_workflow_dispatch",
    )
