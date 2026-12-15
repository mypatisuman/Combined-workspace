"""Build and resolve source-backed knowledge nodes in MongoDB."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from typing import Any, Literal

from combined_ws_contracts.models import utc_now
from combined_ws_db.tenant_guard import TenantScope
from pydantic import BaseModel, Field
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError

_COLLECTION = "knowledge_graph_projections"
_SOURCES = {"memory": "memories", "decision": "project_decisions"}
SourceType = Literal["memory", "decision"]
_PREDICATES = {
    "uses": "uses",
    "requires": "requires",
    "depends on": "depends_on",
    "implements": "implements",
}
_CLAIM = re.compile(
    r"(?P<subject>[\w][\w /+&()'._-]{0,119}?)\s+"
    r"(?P<verb>uses|requires|depends on|implements)\s+(?P<object>[\w][\w /+&()'._-]{0,119})",
    re.IGNORECASE,
)
_HEDGING = re.compile(
    r"\b(if|when|unless|may|might|could|should|would|not|never|we|they|this|it|perhaps|or|instead)\b",
    re.IGNORECASE,
)


class KnowledgeNode(BaseModel):
    id: str
    label: str


class KnowledgeClaim(BaseModel):
    subject_id: str
    predicate: Literal["uses", "requires", "depends_on", "implements"]
    object_id: str
    excerpt: str


class KnowledgeProjection(BaseModel):
    workspace_id: str
    project_id: str
    branch_id: str | None
    source_id: str
    source_type: SourceType = "memory"
    source_version: int
    nodes: list[KnowledgeNode] = Field(max_length=24)
    claims: list[KnowledgeClaim] = Field(max_length=12)
    reviewed: bool = False


class KnowledgeGraphBatch(BaseModel):
    scanned: int
    projected: int
    next_after: str | None = None


class CandidateClaim(BaseModel):
    model_config = {"extra": "forbid", "str_strip_whitespace": True}
    subject: str
    predicate: Literal["uses", "requires", "depends_on", "implements"]
    object: str
    excerpt: str


class CandidateClaims(BaseModel):
    model_config = {"extra": "forbid"}
    claims: list[CandidateClaim]


def _identity(*parts: str) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()


def review_key(memory: dict[str, Any]) -> str:
    return _identity(memory["workspace_id"], memory["project_id"], memory["_id"], str(memory["version"]))


def derive_projection(
    memory: dict[str, Any],
    source_type: SourceType = "memory",
    reviewed: list[CandidateClaim] | None = None,
) -> KnowledgeProjection:
    workspace, project = memory["workspace_id"], memory["project_id"]
    nodes: dict[str, KnowledgeNode] = {}
    claims: dict[tuple[str, str, str], KnowledgeClaim] = {}

    def add_node(label: str) -> str:
        key = " ".join(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", label).casefold()))
        if not key:
            return ""
        node_id = f"kg_{_identity(workspace, project, key)}"
        nodes.setdefault(node_id, KnowledgeNode(id=node_id, label=label.strip()))
        return node_id

    def add_claim(claim: CandidateClaim) -> None:
        subject = add_node(claim.subject)
        target = add_node(claim.object)
        if subject and target and subject != target:
            claims[(subject, claim.predicate, target)] = KnowledgeClaim(
                subject_id=subject,
                object_id=target,
                predicate=claim.predicate,
                excerpt=claim.excerpt,
            )

    for claim in reviewed or []:
        if len(claims) >= 12 or len(nodes) >= 22:
            break
        add_claim(claim)

    text = memory["content"] if source_type == "memory" else memory["statement"]
    parts = re.split(r"(?<=[.!?])\s+|\n+", text[:16000])
    if len(text) > 16000:
        parts.pop()
    for part in parts:
        if len(claims) >= 12 or len(nodes) >= 22:
            break
        sentence = part.strip().rstrip(".")
        match = _CLAIM.fullmatch(sentence)
        if not match or _HEDGING.search(sentence):
            continue
        subject = add_node(match["subject"])
        target = add_node(match["object"])
        if subject and target and subject != target:
            predicate = _PREDICATES[match["verb"].lower()]
            claims[(subject, predicate, target)] = KnowledgeClaim.model_validate(
                {
                    "subject_id": subject,
                    "object_id": target,
                    "predicate": predicate,
                    "excerpt": sentence,
                }
            )

    for tag in memory.get("tags", [])[:12]:
        if len(nodes) >= 24:
            break
        add_node(tag[:120])
    return KnowledgeProjection(
        workspace_id=workspace,
        project_id=project,
        branch_id=memory.get("branch_id"),
        source_id=memory["_id"],
        source_type=source_type,
        source_version=memory["version"],
        nodes=list(nodes.values()),
        claims=list(claims.values()),
        reviewed=bool(reviewed),
    )


def _active_memory_filter() -> dict[str, Any]:
    now = utc_now()
    return {
        "approval_status": "active",
        "scope": {"$in": ["project", "branch", "conversation"]},
        "$and": [
            {"$or": [{"valid_from": None}, {"valid_from": {"$lte": now}}]},
            {"$or": [{"valid_to": None}, {"valid_to": {"$gt": now}}]},
        ],
    }


class KnowledgeGraph:
    def __init__(self, db: AsyncDatabase[dict[str, Any]]) -> None:
        self._db = db

    async def project_source(self, source: dict[str, Any], source_type: SourceType = "memory") -> bool:
        reviewed = None
        if source_type == "memory":
            review = await self._db["knowledge_graph_reviews"].find_one(
                {
                    "_id": review_key(source),
                    "status": "approved",
                    "branch_id": source.get("branch_id"),
                }
            )
            if review:
                reviewed = CandidateClaims.model_validate({"claims": review["claims"]}).claims
        projection = derive_projection(source, source_type, reviewed)
        id_parts = (projection.workspace_id, projection.project_id, projection.source_id)
        # Keep IDs used by the existing memory backfill.
        key = _identity(*id_parts) if source_type == "memory" else _identity("decision", *id_parts)
        try:
            result = await self._db[_COLLECTION].update_one(
                {
                    "_id": key,
                    "$or": [
                        {"source_version": {"$lt": projection.source_version}},
                        {
                            "source_version": projection.source_version,
                            **({} if projection.reviewed else {"reviewed": {"$ne": True}}),
                        },
                    ],
                },
                {"$set": projection.model_dump()},
                upsert=True,
            )
        except DuplicateKeyError:
            return False
        return bool(result.matched_count or result.upserted_id)

    async def rebuild(
        self,
        scope: TenantScope,
        project: str,
        branch: str,
        after: str | None,
        limit: int,
    ) -> KnowledgeGraphBatch:
        scope.assert_write_role()
        scope.assert_project_allowed(project)
        scope.assert_branch_allowed(branch)
        query = {
            **scope.scoped_filter({"project_id": project, "branch_id": branch}),
            **_active_memory_filter(),
        }
        if after is not None:
            query["_id"] = {"$gt": after}
        rows = (
            await self._db["memories"].find(query).sort("_id", 1).limit(limit + 1).to_list(length=limit + 1)
        )
        projected = 0
        for memory in rows[:limit]:
            projected += await self.project_source(memory)
        return KnowledgeGraphBatch(
            scanned=min(limit, len(rows)),
            projected=projected,
            next_after=rows[limit - 1]["_id"] if len(rows) > limit else None,
        )

    async def current(
        self,
        scope: TenantScope,
        project: str,
        selector: dict[str, Any],
        limit: int,
        *,
        memory_only: bool = False,
    ) -> list[KnowledgeProjection]:
        """Resolve projections through current source versions and active branch grants."""
        scope.assert_project_allowed(project)
        identity = scope.scoped_filter({"project_id": project})
        branch_ids = (
            {"$in": sorted(scope.allowed_branch_ids)} if scope.allowed_branch_ids is not None else None
        )
        query = {**selector, **identity}
        if branch_ids is not None:
            query["branch_id"] = branch_ids
        if memory_only:
            query["source_type"] = {"$in": ["memory", None]}
        rows = await self._db[_COLLECTION].find(query).sort("_id", 1).limit(limit).to_list(length=limit)
        if not rows:
            return []
        branches = {row["branch_id"] for row in rows if row["branch_id"] is not None}
        active_branches = (
            await self._db["branches"]
            .find(
                {**identity, "_id": {"$in": list(branches)}, "status": "active"},
                {"_id": 1},
            )
            .to_list(length=len(branches))
            if branches
            else []
        )
        active_ids = [row["_id"] for row in active_branches] + [None]
        current = {}
        for kind, collection in _SOURCES.items():
            ids = [row["source_id"] for row in rows if row.get("source_type", "memory") == kind]
            if not ids:
                continue
            eligible = _active_memory_filter() if kind == "memory" else {"status": "active"}
            sources = (
                await self._db[collection]
                .find(
                    {
                        **identity,
                        **eligible,
                        "_id": {"$in": ids},
                        "branch_id": {"$in": active_ids},
                    },
                    {"_id": 1, "branch_id": 1, "version": 1},
                )
                .to_list(length=len(ids))
            )
            current.update({(kind, row["_id"]): (row.get("branch_id"), row["version"]) for row in sources})
        return [
            KnowledgeProjection.model_validate({key: value for key, value in row.items() if key != "_id"})
            for row in rows
            if current.get((row.get("source_type", "memory"), row["source_id"]))
            == (row["branch_id"], row["source_version"])
        ]


class KnowledgeGraphReconciler:
    """Restartable scan over the approved source collections."""

    def __init__(self, db: AsyncDatabase[dict[str, Any]]) -> None:
        self._db = db
        self._graph = KnowledgeGraph(db)

    async def run_batch(self, source_type: SourceType, limit: int = 50) -> KnowledgeGraphBatch:
        state = self._db["knowledge_graph_sync"]
        await state.update_one(
            {"_id": source_type},
            {"$setOnInsert": {"after": None, "revision": 0}},
            upsert=True,
        )
        checkpoint = await state.find_one({"_id": source_type})
        if checkpoint is None:
            raise RuntimeError("Knowledge graph checkpoint was unavailable.")
        query: dict[str, Any] = _active_memory_filter() if source_type == "memory" else {"status": "active"}
        after = checkpoint["after"]
        if after is not None:
            query["_id"] = {"$gt": after}
        rows = (
            await self._db[_SOURCES[source_type]]
            .find(query)
            .sort("_id", 1)
            .limit(limit + 1)
            .to_list(length=limit + 1)
        )
        projected = 0
        for row in rows[:limit]:
            identity = {"workspace_id": row["workspace_id"], "project_id": row["project_id"]}
            if not await self._db["workspaces"].find_one(
                {
                    "_id": row["workspace_id"],
                    "is_archived": {"$ne": True},
                }
            ):
                continue
            if not await self._db["projects"].find_one(
                {
                    "_id": row["project_id"],
                    "workspace_id": row["workspace_id"],
                    "status": "active",
                }
            ):
                continue
            branch = row.get("branch_id")
            if branch is not None and not await self._db["branches"].find_one(
                {
                    **identity,
                    "_id": branch,
                    "status": "active",
                }
            ):
                continue
            if source_type == "memory" and branch is None and row["scope"] != "project":
                continue
            projected += await self._graph.project_source(row, source_type)
        next_after = rows[limit - 1]["_id"] if len(rows) > limit else None
        # Failed batches do not advance. Concurrent ticks can write the same projections
        # but only one can advance a given checkpoint revision.
        await state.update_one(
            {"_id": source_type, "revision": checkpoint["revision"]},
            {"$set": {"after": next_after, "updated_at": utc_now()}, "$inc": {"revision": 1}},
        )
        return KnowledgeGraphBatch(scanned=min(limit, len(rows)), projected=projected, next_after=next_after)
