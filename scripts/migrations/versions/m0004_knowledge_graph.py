"""Create indexes for source-backed, branch-scoped graph projections."""

from typing import Any

from pymongo import ASCENDING
from pymongo.database import Database

VERSION = "0004"
NAME = "knowledge_graph_projections"


def upgrade(db: Database[dict[str, Any]]) -> None:
    graphs = db["knowledge_graph_projections"]
    identity = [("workspace_id", ASCENDING), ("project_id", ASCENDING)]
    graphs.create_index([*identity, ("source_id", ASCENDING)], name="idx_graph_source")
    graphs.create_index(
        [*identity, ("nodes.id", ASCENDING), ("branch_id", ASCENDING)],
        name="idx_graph_node_branch",
    )
