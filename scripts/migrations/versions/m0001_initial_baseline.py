"""Migration 0001: Initialize baseline schema_migrations tracking and system metadata."""

from __future__ import annotations

from datetime import UTC, datetime

from pymongo import ASCENDING
from pymongo.database import Database

VERSION = "0001"
NAME = "initial_baseline"


def upgrade(db: Database) -> None:
    """Create baseline system_metadata document and unique version index."""
    db["system_metadata"].create_index(
        [("key", ASCENDING)],
        unique=True,
        name="uniq_system_metadata_key",
    )
    db["system_metadata"].update_one(
        {"key": "baseline"},
        {
            "$setOnInsert": {
                "key": "baseline",
                "schema_version": 1,
                "primary_database": "mongodb",
                "initialized_at": datetime.now(UTC),
            }
        },
        upsert=True,
    )
