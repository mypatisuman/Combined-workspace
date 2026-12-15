"""Hierarchical scope resolution and query analysis for Combined WS RAG."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from combined_ws_contracts.rag import RetrievalRequest
from combined_ws_db.errors import ReferentialIntegrityError
from combined_ws_db.tenant_guard import TenantScope
from pymongo.asynchronous.database import AsyncDatabase

_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "how",
        "in",
        "is",
        "it",
        "of",
        "on",
        "or",
        "that",
        "the",
        "this",
        "to",
        "what",
        "when",
        "where",
        "which",
        "with",
    }
)


def extract_query_terms(query: str) -> tuple[str, ...]:
    """Extract normalized non-stopword search terms from an incoming user query."""
    tokens = re.findall(r"[a-z0-9_.-]{2,}", query.lower())
    seen: list[str] = []
    for tok in tokens:
        if tok not in _STOPWORDS and tok not in seen:
            seen.append(tok)
    return tuple(seen)


@dataclass(frozen=True)
class ResolvedRetrievalScope:
    """Authorized workspace, project, branch hierarchy, and query analysis."""

    workspace_id: str
    project_id: str
    project_name: str
    project_summary: str
    active_branch_id: str | None
    active_branch_name: str
    ancestor_branch_ids: tuple[str, ...]
    dependency_branch_ids: tuple[str, ...]
    other_branch_ids: tuple[str, ...]
    active_conversation_id: str | None
    query_terms: tuple[str, ...]
    descendant_branch_ids: tuple[str, ...] = ()
    include_project_scope: bool = True
    include_workspace_scope: bool = True

    @property
    def prioritized_branch_ids(self) -> tuple[str, ...]:
        """Ordered unique branch IDs from highest to lowest hierarchical relevance."""
        ordered: list[str] = []
        if self.active_branch_id:
            ordered.append(self.active_branch_id)
        for bid in (
            *self.descendant_branch_ids,
            *self.ancestor_branch_ids,
            *self.dependency_branch_ids,
            *self.other_branch_ids,
        ):
            if bid not in ordered:
                ordered.append(bid)
        return tuple(ordered)


class HierarchicalScopeResolver:
    """Resolves authorized project and branch dependency scopes from MongoDB."""

    def __init__(self, db: AsyncDatabase[dict[str, Any]]) -> None:
        self._db = db

    async def resolve(
        self,
        scope: TenantScope,
        request: RetrievalRequest,
        *,
        session: Any | None = None,
    ) -> ResolvedRetrievalScope:
        scope.assert_project_allowed(request.project_id)

        project = await self._db["projects"].find_one(
            {
                "_id": request.project_id,
                "workspace_id": scope.workspace_id,
                "status": {"$ne": "deleted"},
            },
            session=session,
        )
        if project is None:
            raise ReferentialIntegrityError(
                f"Project '{request.project_id}' not found in workspace '{scope.workspace_id}'."
            )

        active_branch_name = ""
        ancestors: list[str] = []
        dependencies: list[str] = []
        descendants: list[str] = []
        branch_filter: dict[str, Any] = {
            **scope.scoped_filter({"project_id": request.project_id}),
            "status": {"$ne": "deleted"},
        }
        if scope.allowed_branch_ids is not None:
            branch_filter["_id"] = {"$in": sorted(scope.allowed_branch_ids)}

        if request.branch_id is not None:
            scope.assert_branch_allowed(request.branch_id)
            branch = await self._db["branches"].find_one(
                {
                    **scope.scoped_filter({"_id": request.branch_id, "project_id": request.project_id}),
                    "status": {"$ne": "deleted"},
                },
                session=session,
            )
            if branch is None:
                raise ReferentialIntegrityError(
                    f"Branch '{request.branch_id}' not found in project '{request.project_id}'."
                )
            active_branch_name = str(branch.get("name", ""))
            ancestor_refs = branch.get("ancestor_ids", [])
            dependency_refs = (
                branch.get("depends_on_branch_ids", []) if request.include_cross_branch_dependencies else []
            )
            referenced = set(ancestor_refs) | set(dependency_refs)
            if scope.allowed_branch_ids is not None:
                referenced.intersection_update(scope.allowed_branch_ids)
            if referenced:
                rows = (
                    await self._db["branches"]
                    .find({**branch_filter, "_id": {"$in": sorted(referenced)}}, session=session)
                    .to_list(length=len(referenced))
                )
                valid = {row["_id"] for row in rows}
                ancestors = [bid for bid in ancestor_refs if bid in valid]
                dependencies = [bid for bid in dependency_refs if bid in valid]

            if request.include_descendants:
                rows = (
                    await self._db["branches"]
                    .find({**branch_filter, "ancestor_ids": request.branch_id}, session=session)
                    .to_list(length=None)
                )
                descendants = sorted(row["_id"] for row in rows)

        other_branches: list[str] = []
        if request.include_other_branches or request.branch_id is None:
            all_project_branches = (
                await self._db["branches"]
                .find(
                    branch_filter,
                    session=session,
                )
                .to_list(length=None)
            )
            excluded = {request.branch_id, *ancestors, *dependencies}
            for br in all_project_branches:
                bid = br["_id"]
                if bid in excluded:
                    continue
                if scope.allowed_branch_ids is None or bid in scope.allowed_branch_ids:
                    other_branches.append(bid)

        return ResolvedRetrievalScope(
            workspace_id=scope.workspace_id,
            project_id=request.project_id,
            project_name=str(project.get("name", "")),
            project_summary=str(project.get("description", "")),
            active_branch_id=request.branch_id,
            active_branch_name=active_branch_name,
            ancestor_branch_ids=tuple(ancestors),
            dependency_branch_ids=tuple(dependencies),
            other_branch_ids=tuple(sorted(other_branches)),
            active_conversation_id=request.conversation_id,
            query_terms=extract_query_terms(request.query),
            descendant_branch_ids=tuple(descendants),
            include_project_scope=True,
            include_workspace_scope=request.include_workspace_scope,
        )
