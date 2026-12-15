"""Index expiring OAuth grants and hashed pending authorization codes."""

from typing import Any

from pymongo import ASCENDING
from pymongo.database import Database

VERSION = "0011"
NAME = "oauth_state"


def upgrade(db: Database[dict[str, Any]]) -> None:
    db["oauth_grants"].create_index(
        [("expires_at", ASCENDING)], name="idx_oauth_grants_expiration", expireAfterSeconds=0,
    )
    db["oauth_grants"].create_index(
        [("issuer", ASCENDING), ("code_hash", ASCENDING)],
        name="uq_oauth_pending_code", unique=True,
        partialFilterExpression={"code_hash": {"$exists": True}},
    )
