"""Index durable extraction polling and lease recovery."""

from pymongo import ASCENDING
from pymongo.database import Database

VERSION = "0010"
NAME = "extraction_dispatch"


def upgrade(db: Database) -> None:
    jobs = db["sync_jobs"]
    for field in ("next_attempt_at", "lease_until"):
        jobs.create_index(
            [("job_type", ASCENDING), ("status", ASCENDING), (field, ASCENDING), ("updated_at", ASCENDING)],
            name=f"idx_sync_jobs_{field}",
        )
