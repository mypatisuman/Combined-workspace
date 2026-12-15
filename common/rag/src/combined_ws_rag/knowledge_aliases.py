"""Reviewed concept equivalences backed by two current graph sources."""

from __future__ import annotations

from typing import Any

from combined_ws_db.errors import ConcurrencyConflictError, ReferentialIntegrityError
from combined_ws_db.tenant_guard import TenantScope
from pydantic import BaseModel, ConfigDict, Field
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError

from combined_ws_rag.knowledge_graph import KnowledgeGraph, SourceType, _identity


class AliasWitness(BaseModel):
    model_config = ConfigDict(extra="forbid")
    node_id: str = Field(pattern=r"^kg_[0-9a-f]{64}$")
    source_id: str = Field(min_length=1, max_length=100)
    source_type: SourceType = "memory"
    source_version: int = Field(ge=1)


class KnowledgeAlias(BaseModel):
    model_config = ConfigDict(extra="forbid")
    alias: AliasWitness
    canonical: AliasWitness


class KnowledgeAliases:
    def __init__(self, db: AsyncDatabase[dict[str, Any]]) -> None:
        self._db = db
        self._graph = KnowledgeGraph(db)

    async def _valid(
        self,
        scope: TenantScope,
        project: str,
        links: list[KnowledgeAlias],
    ) -> list[KnowledgeAlias]:
        witnesses = [w for link in links for w in (link.alias, link.canonical)]
        if not witnesses:
            return []
        projections = await self._graph.current(
            scope,
            project,
            {"source_id": {"$in": sorted({w.source_id for w in witnesses})}},
            len(witnesses) * 2,
        )
        nodes = {(p.source_type, p.source_id, p.source_version, n.id) for p in projections for n in p.nodes}
        return [
            link
            for link in links
            if all(
                (w.source_type, w.source_id, w.source_version, w.node_id) in nodes
                for w in (link.alias, link.canonical)
            )
        ]

    async def create(self, scope: TenantScope, project: str, link: KnowledgeAlias) -> KnowledgeAlias:
        scope.assert_admin_role()
        scope.assert_project_allowed(project)
        if link.alias.node_id == link.canonical.node_id or not await self._valid(scope, project, [link]):
            raise ReferentialIntegrityError("Choose distinct nodes supported by current authorized sources.")
        identity = scope.scoped_filter({"project_id": project})
        collection = self._db["knowledge_graph_aliases"]
        key = _identity(scope.workspace_id, project, link.alias.node_id)
        if await collection.find_one(
            {
                **identity,
                "_id": {"$ne": key},
                "$or": [
                    {"canonical.node_id": link.alias.node_id},
                    {"alias.node_id": link.canonical.node_id},
                ],
            }
        ):
            raise ConcurrencyConflictError("Alias links must point directly to a canonical node.")
        try:
            await collection.update_one(
                {"_id": key, "canonical.node_id": link.canonical.node_id},
                {"$set": {**identity, **link.model_dump(), "reviewed_by": scope.actor_user_id}},
                upsert=True,
            )
        except DuplicateKeyError as exc:
            raise ConcurrencyConflictError("This alias already points to another node.") from exc
        return link

    async def current(
        self,
        scope: TenantScope,
        project: str,
        node_ids: list[str] | None = None,
        limit: int = 20,
    ) -> list[KnowledgeAlias]:
        scope.assert_project_allowed(project)
        query = scope.scoped_filter({"project_id": project})
        if node_ids is not None:
            query["$or"] = [
                {"alias.node_id": {"$in": node_ids}},
                {"canonical.node_id": {"$in": node_ids}},
            ]
        rows = (
            await self._db["knowledge_graph_aliases"]
            .find(query)
            .sort("_id", 1)
            .limit(limit)
            .to_list(length=limit)
        )
        return await self._valid(
            scope, project, [KnowledgeAlias(alias=row["alias"], canonical=row["canonical"]) for row in rows]
        )
