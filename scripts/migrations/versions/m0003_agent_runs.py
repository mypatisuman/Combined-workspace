"""Persist bounded agent run checkpoints and support scoped history lookups."""

from contextlib import suppress
from typing import Any

from pymongo import ASCENDING, DESCENDING
from pymongo.database import Database

VERSION = "0003"
NAME = "agent_run_checkpoints"

VALIDATOR = {
    "$jsonSchema": {
        "bsonType": "object",
        "required": [
            "_id",
            "workspace_id",
            "project_id",
            "branch_id",
            "actor_user_id",
            "request_id",
            "input_hash",
            "status",
            "checkpoints",
            "created_at",
            "updated_at",
        ],
        "properties": {
            **{
                field: {"bsonType": "string"}
                for field in (
                    "_id",
                    "workspace_id",
                    "project_id",
                    "branch_id",
                    "actor_user_id",
                    "request_id",
                    "input_hash",
                )
            },
            "status": {"enum": ["running", "completed", "failed"]},
            "checkpoints": {"bsonType": "array", "maxItems": 2},
            "created_at": {"bsonType": "date"},
            "updated_at": {"bsonType": "date"},
        },
    }
}


def upgrade(db: Database[dict[str, Any]]) -> None:
    if "agent_runs" not in db.list_collection_names():
        try:
            db.create_collection("agent_runs", validator=VALIDATOR)
        except NotImplementedError:
            db.create_collection("agent_runs")
    else:
        with suppress(NotImplementedError):
            db.command("collMod", "agent_runs", validator=VALIDATOR)
    db["agent_runs"].create_index(
        [
            ("workspace_id", ASCENDING),
            ("project_id", ASCENDING),
            ("branch_id", ASCENDING),
            ("actor_user_id", ASCENDING),
            ("created_at", DESCENDING),
        ],
        name="idx_agent_runs_actor_branch_time",
    )
