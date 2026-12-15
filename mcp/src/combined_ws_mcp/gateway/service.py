"""MCP Gateway service bridging authenticated MCP tool calls to Combined WS engines."""

from __future__ import annotations

import asyncio
from typing import Any

from combined_ws_contracts.enums import (
    IngestionOrigin,
    MemoryCategory,
    MemoryScope,
    MemoryStatus,
    WorkspaceRole,
)
from combined_ws_contracts.handoffs import HandoffResult
from combined_ws_contracts.ingestion import IngestionEventType, IngestionInput
from combined_ws_contracts.models import (
    AuditLogDoc,
    ConflictDoc,
    MemoryDoc,
    MemorySourceDoc,
    ProjectDecisionDoc,
)
from combined_ws_contracts.rag import RetrievalRequest
from combined_ws_db.errors import ConcurrencyConflictError, ReferentialIntegrityError, TenantIsolationError
from combined_ws_db.repositories import MemoryRepository
from combined_ws_db.tenant_guard import TenantScope
from combined_ws_memory import MemoryIngestionService, compute_content_hash, normalize_content
from combined_ws_rag.graph_routing import GraphRouter
from combined_ws_rag.handoffs import HandoffService
from combined_ws_rag.rag_engine import HierarchicalHybridRAGEngine
from combined_ws_rag.strict_memory import StrictMemoryService
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.asynchronous.mongo_client import AsyncMongoClient
from pymongo.errors import PyMongoError

from combined_ws_mcp.gateway.rate_limit import MCPRateLimiter
from combined_ws_mcp.protocols import (
    AnswerFromMemoryInput,
    CreateHandoffInput,
    GetBranchContextInput,
    GetMemoryHistoryInput,
    GetMemoryInput,
    GetProjectContextInput,
    GetSyncStatusInput,
    ListBranchesInput,
    ListProjectsInput,
    MCPCallerContext,
    ProposeDecisionUpdateInput,
    ProposeMemoryInput,
    RecordInteractionInput,
    ReportConflictInput,
    ResolveConversationInput,
    ResumeWorkflowHandoffInput,
    RetrieveContextInput,
    SaveWorkflowHandoffInput,
    SearchMemoriesInput,
)


class MCPGatewayService:
    """Implements MCP tools with strict auth, tenant scope, and auditing."""

    def __init__(
        self,
        db: AsyncDatabase[dict[str, Any]],
        *,
        rag_engine: HierarchicalHybridRAGEngine | None = None,
        ingestion_service: MemoryIngestionService | None = None,
        ingestion_client: AsyncMongoClient[dict[str, Any]] | None = None,
        rate_limiter: MCPRateLimiter | None = None,
    ) -> None:
        self._db = db
        self._rag = rag_engine or HierarchicalHybridRAGEngine(db)
        self._graph_router = GraphRouter(db, self._rag)
        self._ingestion = ingestion_service or MemoryIngestionService(
            db, transactional_client=ingestion_client
        )
        self._mem_repo = MemoryRepository(db)
        self._rate_limiter = rate_limiter or MCPRateLimiter()

    async def _audit(
        self,
        *,
        workspace_id: str | None,
        caller: MCPCallerContext,
        tool_name: str,
        resource_type: str,
        resource_id: str,
        outcome: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        log = AuditLogDoc(
            workspace_id=workspace_id,
            actor_user_id=caller.actor_user_id,
            action=f"mcp.tool.{tool_name}",
            resource_type=resource_type,
            resource_id=resource_id,
            outcome=outcome,  # type: ignore[arg-type]
            metadata={"client_id": caller.client_id, "jti": caller.token_jti, **(metadata or {})},
        )
        await self._db["audit_logs"].insert_one(log.model_dump(by_alias=True))

    async def _authorize(
        self,
        caller: MCPCallerContext,
        workspace_id: str,
        *,
        tool_name: str,
        require_write: bool = False,
        rate_limit: bool = True,
    ) -> TenantScope:
        if rate_limit:
            await self._rate_limiter.acheck(f"{caller.actor_user_id}:{caller.client_id}")

        required_oauth_scope = "mcp:write" if require_write else "mcp:read"
        if required_oauth_scope not in caller.scopes and (require_write or "mcp:write" not in caller.scopes):
            await self._audit(
                workspace_id=workspace_id,
                caller=caller,
                tool_name=tool_name,
                resource_type="workspace",
                resource_id=workspace_id,
                outcome="deny",
                metadata={"reason": f"Missing OAuth scope {required_oauth_scope}"},
            )
            raise TenantIsolationError(f"Missing required OAuth scope '{required_oauth_scope}'.")

        member = await self._db["workspace_members"].find_one(
            {
                "workspace_id": workspace_id,
                "user_id": caller.actor_user_id,
                "status": "active",
            }
        )
        if (
            member is None
            or not await self._db["workspaces"].find_one(
                {"_id": workspace_id, "is_archived": {"$ne": True}}, {"_id": 1}
            )
            or not await self._db["users"].find_one(
                {"_id": caller.actor_user_id, "is_active": True}, {"_id": 1}
            )
        ):
            await self._audit(
                workspace_id=workspace_id,
                caller=caller,
                tool_name=tool_name,
                resource_type="workspace",
                resource_id=workspace_id,
                outcome="deny",
                metadata={"reason": "Active user and workspace membership are required"},
            )
            raise TenantIsolationError(
                f"Actor '{caller.actor_user_id}' does not belong to workspace '{workspace_id}'."
            )

        allowed_proj = member.get("allowed_project_ids")
        allowed_branches = member.get("allowed_branch_ids")
        scope = TenantScope(
            actor_user_id=caller.actor_user_id,
            workspace_id=workspace_id,
            role=WorkspaceRole(member["role"]),
            allowed_project_ids=frozenset(allowed_proj) if allowed_proj is not None else None,
            allowed_branch_ids=frozenset(allowed_branches) if allowed_branches is not None else None,
        )
        if require_write:
            try:
                scope.assert_write_role()
            except TenantIsolationError:
                await self._audit(
                    workspace_id=workspace_id,
                    caller=caller,
                    tool_name=tool_name,
                    resource_type="workspace",
                    resource_id=workspace_id,
                    outcome="deny",
                    metadata={"reason": "Viewer role cannot execute MCP write tool"},
                )
                raise
        return scope

    @staticmethod
    def _project_filter(scope: TenantScope) -> dict[str, Any]:
        query: dict[str, Any] = {"workspace_id": scope.workspace_id, "status": "active"}
        if scope.allowed_project_ids is not None:
            query["_id"] = {"$in": sorted(scope.allowed_project_ids)}
        return query

    @staticmethod
    def _branch_restriction(
        scope: TenantScope, field: str, *, include_shared: bool = False
    ) -> dict[str, Any]:
        if scope.allowed_branch_ids is None:
            return {}
        allowed: list[str | None] = [*sorted(scope.allowed_branch_ids)]
        if include_shared:
            allowed.append(None)
        return {field: {"$in": allowed}}

    async def _active_target(
        self,
        scope: TenantScope,
        project: str,
        branch: str | None = None,
    ) -> bool:
        scope.assert_project_allowed(project)
        if branch is not None:
            scope.assert_branch_allowed(branch)
        if not await self._db["projects"].find_one(
            {**self._project_filter(scope), "_id": project}, {"_id": 1}
        ):
            return False
        return (
            branch is None
            or await self._db["branches"].find_one(
                {**scope.scoped_filter({"_id": branch, "project_id": project}), "status": "active"},
                {"_id": 1},
            )
            is not None
        )

    async def _require_target(
        self,
        scope: TenantScope,
        project: str,
        branch: str | None,
        *,
        write: bool = False,
    ) -> None:
        if write and branch is None and scope.allowed_branch_ids is not None:
            raise TenantIsolationError("Project-wide write requires access to all project branches.")
        if not await self._active_target(scope, project, branch):
            raise ReferentialIntegrityError("The requested project or branch is unavailable.")

    async def _conversation(
        self,
        scope: TenantScope,
        project: str,
        conversation: str,
        branch: str | None = None,
    ) -> dict[str, Any] | None:
        scope.assert_project_allowed(project)
        query = {
            **scope.scoped_filter({"_id": conversation, "project_id": project}),
            **self._branch_restriction(scope, "branch_id"),
            "status": "active",
        }
        if branch is not None:
            scope.assert_branch_allowed(branch)
            query["branch_id"] = branch
        return await self._db["conversations"].find_one(query, {"branch_id": 1})

    async def list_workspaces(self, caller: MCPCallerContext) -> dict[str, Any]:
        await self._rate_limiter.acheck(f"{caller.actor_user_id}:{caller.client_id}")
        if "mcp:read" not in caller.scopes and "mcp:write" not in caller.scopes:
            raise TenantIsolationError("Missing mcp:read scope.")
        if not await self._db["users"].find_one({"_id": caller.actor_user_id, "is_active": True}, {"_id": 1}):
            raise TenantIsolationError("An active user is required.")

        memberships = (
            await self._db["workspace_members"]
            .find({"user_id": caller.actor_user_id, "status": "active"})
            .limit(100)
            .to_list(length=100)
        )
        ws_ids = [m["workspace_id"] for m in memberships]
        role_by_ws = {m["workspace_id"]: m["role"] for m in memberships}
        workspaces = []
        if ws_ids:
            docs = (
                await self._db["workspaces"]
                .find({"_id": {"$in": ws_ids}, "is_archived": {"$ne": True}})
                .limit(100)
                .to_list(length=100)
            )
            workspaces = [
                {
                    "workspace_id": w["_id"],
                    "name": w["name"],
                    "slug": w["slug"],
                    "kind": w["kind"],
                    "role": role_by_ws.get(w["_id"], "viewer"),
                }
                for w in docs
            ]
        await self._audit(
            workspace_id=None,
            caller=caller,
            tool_name="list_workspaces",
            resource_type="workspace",
            resource_id="*",
            outcome="allow",
            metadata={"count": len(workspaces)},
        )
        return {"workspaces": workspaces, "count": len(workspaces)}

    async def list_projects(self, caller: MCPCallerContext, params: ListProjectsInput) -> dict[str, Any]:
        scope = await self._authorize(caller, params.workspace_id, tool_name="list_projects")
        query = self._project_filter(scope)
        docs = await self._db["projects"].find(query).limit(100).to_list(length=100)
        projects = [
            {
                "project_id": p["_id"],
                "name": p["name"],
                "slug": p["slug"],
                "description": p.get("description", ""),
            }
            for p in docs
        ]
        await self._audit(
            workspace_id=params.workspace_id,
            caller=caller,
            tool_name="list_projects",
            resource_type="project",
            resource_id="*",
            outcome="allow",
        )
        return {"workspace_id": params.workspace_id, "projects": projects, "count": len(projects)}

    async def list_branches(self, caller: MCPCallerContext, params: ListBranchesInput) -> dict[str, Any]:
        scope = await self._authorize(caller, params.workspace_id, tool_name="list_branches")
        await self._require_target(scope, params.project_id, None)
        allowed = scope.allowed_branch_ids
        docs = (
            await self._db["branches"]
            .find(
                {
                    **scope.scoped_filter({"project_id": params.project_id}),
                    **self._branch_restriction(scope, "_id"),
                    "status": "active",
                }
            )
            .limit(200)
            .to_list(length=200)
        )
        branches = [
            {
                "branch_id": b["_id"],
                "name": b["name"],
                "slug": b["slug"],
                "parent_branch_id": b.get("parent_branch_id")
                if allowed is None or b.get("parent_branch_id") in allowed
                else None,
                "depth": b.get("depth", 0),
                "depends_on_branch_ids": [
                    ref for ref in b.get("depends_on_branch_ids", []) if allowed is None or ref in allowed
                ],
                "primary_provider": b.get("primary_provider"),
            }
            for b in docs
        ]
        await self._audit(
            workspace_id=params.workspace_id,
            caller=caller,
            tool_name="list_branches",
            resource_type="branch",
            resource_id=params.project_id,
            outcome="allow",
        )
        return {"project_id": params.project_id, "branches": branches, "count": len(branches)}

    async def get_project_context(
        self, caller: MCPCallerContext, params: GetProjectContextInput
    ) -> dict[str, Any]:
        scope = await self._authorize(caller, params.workspace_id, tool_name="get_project_context")
        await self._require_target(scope, params.project_id, None)
        pkg = await self._rag.retrieve_context(
            scope,
            RetrievalRequest(
                project_id=params.project_id,
                branch_id=None,
                query=params.query,
                max_tokens=params.max_tokens,
                include_other_branches=True,
            ),
        )
        await self._audit(
            workspace_id=params.workspace_id,
            caller=caller,
            tool_name="get_project_context",
            resource_type="project",
            resource_id=params.project_id,
            outcome="allow",
            metadata={"trace_id": pkg.retrieval_trace_id},
        )
        return pkg.model_dump(mode="json")

    async def get_branch_context(
        self, caller: MCPCallerContext, params: GetBranchContextInput
    ) -> dict[str, Any]:
        scope = await self._authorize(caller, params.workspace_id, tool_name="get_branch_context")
        await self._require_target(scope, params.project_id, params.branch_id)
        pkg = await self._rag.retrieve_context(
            scope,
            RetrievalRequest(
                project_id=params.project_id,
                branch_id=params.branch_id,
                query=params.query,
                max_tokens=params.max_tokens,
                include_cross_branch_dependencies=True,
                include_descendants=params.include_descendants,
            ),
        )
        await self._audit(
            workspace_id=params.workspace_id,
            caller=caller,
            tool_name="get_branch_context",
            resource_type="branch",
            resource_id=params.branch_id,
            outcome="allow",
            metadata={"trace_id": pkg.retrieval_trace_id},
        )
        return pkg.model_dump(mode="json")

    async def resolve_conversation(
        self, caller: MCPCallerContext, params: ResolveConversationInput
    ) -> dict[str, Any]:
        scope = await self._authorize(caller, params.workspace_id, tool_name="resolve_conversation")
        if params.project_id is not None:
            scope.assert_project_allowed(params.project_id)
        if params.branch_id is not None:
            scope.assert_branch_allowed(params.branch_id)

        if params.external_conversation_id:
            conv_map = await self._db["provider_conversation_mappings"].find_one(
                {
                    **scope.scoped_filter(
                        {
                            "provider": params.provider.value,
                            "external_conversation_id": params.external_conversation_id,
                        }
                    ),
                    **self._branch_restriction(scope, "branch_id"),
                }
            )
            if (
                conv_map is not None
                and (params.project_id is None or conv_map["project_id"] == params.project_id)
                and (params.branch_id is None or conv_map["branch_id"] == params.branch_id)
                and await self._active_target(scope, conv_map["project_id"], conv_map["branch_id"])
                and await self._conversation(
                    scope,
                    conv_map["project_id"],
                    conv_map["conversation_id"],
                    conv_map["branch_id"],
                )
            ):
                await self._audit(
                    workspace_id=params.workspace_id,
                    caller=caller,
                    tool_name="resolve_conversation",
                    resource_type="conversation",
                    resource_id=conv_map["conversation_id"],
                    outcome="allow",
                )
                return {
                    "resolved": True,
                    "match_type": "conversation_mapping",
                    "project_id": conv_map["project_id"],
                    "branch_id": conv_map["branch_id"],
                    "conversation_id": conv_map["conversation_id"],
                }

        if params.external_project_ref:
            proj_map = await self._db["provider_project_mappings"].find_one(
                {
                    **scope.scoped_filter(
                        {
                            "provider": params.provider.value,
                            "external_project_ref": params.external_project_ref,
                        }
                    ),
                    **self._branch_restriction(scope, "default_branch_id", include_shared=True),
                }
            )
            if (
                proj_map is not None
                and (params.project_id is None or proj_map["project_id"] == params.project_id)
                and (params.branch_id is None or proj_map.get("default_branch_id") == params.branch_id)
                and await self._active_target(
                    scope, proj_map["project_id"], proj_map.get("default_branch_id")
                )
            ):
                return {
                    "resolved": True,
                    "match_type": "project_mapping",
                    "project_id": proj_map["project_id"],
                    "branch_id": proj_map.get("default_branch_id"),
                    "conversation_id": None,
                }

        if (
            params.project_id
            and params.branch_id
            and await self._active_target(scope, params.project_id, params.branch_id)
        ):
            return {
                "resolved": True,
                "match_type": "explicit_selection",
                "project_id": params.project_id,
                "branch_id": params.branch_id,
                "conversation_id": None,
            }

        projects = await self._db["projects"].find(self._project_filter(scope)).limit(25).to_list(length=25)
        return {
            "resolved": False,
            "reason": "No matching native conversation or project mapping; select a target project/branch.",
            "candidate_projects": [
                {"project_id": p["_id"], "name": p["name"], "slug": p["slug"]} for p in projects
            ],
        }

    async def retrieve_context(
        self, caller: MCPCallerContext, params: RetrieveContextInput
    ) -> dict[str, Any]:
        scope = await self._authorize(caller, params.workspace_id, tool_name="retrieve_context")
        project_ids = [params.project_id, *params.compare_project_ids]
        for project_id in project_ids:
            await self._require_target(
                scope, project_id, params.branch_id if project_id == params.project_id else None
            )
        if params.conversation_id:
            conversation = await self._conversation(
                scope, params.project_id, params.conversation_id, params.branch_id
            )
            if conversation is None or not await self._active_target(
                scope,
                params.project_id,
                conversation["branch_id"],
            ):
                raise ReferentialIntegrityError("The requested conversation is unavailable.")
        request = RetrievalRequest(
            project_id=params.project_id,
            branch_id=params.branch_id,
            conversation_id=params.conversation_id,
            query=params.query,
            max_tokens=params.max_tokens // len(project_ids),
            top_k=params.top_k,
            include_cross_branch_dependencies=params.include_cross_branch_dependencies,
            include_other_branches=params.include_other_branches,
            include_descendants=params.include_descendants,
            agentic=params.agentic,
        )
        if params.graph_routing:
            budget = params.max_tokens // 2
            narrowed = request.model_copy(
                update={
                    "max_tokens": params.max_tokens - budget,
                    "include_workspace_scope": False,
                }
            )
            async with asyncio.timeout(20):
                initial = await self._rag.retrieve_context(scope, narrowed)
                graph, extras = await self._graph_router.route(
                    scope,
                    narrowed,
                    [initial],
                    params.handoff_memory_id,
                    budget,
                    None,
                )
            graph_contexts = extras if params.handoff_memory_id else [initial, *extras]
            if graph.relation in {"needs_clarification", "no_matching_evidence"}:
                graph_contexts = []
            await self._audit(
                workspace_id=params.workspace_id,
                caller=caller,
                tool_name="retrieve_context",
                resource_type="project",
                resource_id=params.project_id,
                outcome="allow",
                metadata={"trace_id": initial.retrieval_trace_id, "graph": graph.model_dump(mode="json")},
            )
            return {
                "graph": graph.model_dump(mode="json"),
                "contexts": [context.model_dump(mode="json") for context in graph_contexts],
            }
        requests = [request] + [
            RetrievalRequest(
                project_id=project_id,
                query=request.query,
                top_k=request.top_k,
                max_tokens=request.max_tokens,
                agentic=request.agentic,
            )
            for project_id in params.compare_project_ids
        ]
        contexts = []
        for item in requests:
            pkg = await self._rag.retrieve_context(scope, item)
            await self._audit(
                workspace_id=params.workspace_id,
                caller=caller,
                tool_name="retrieve_context",
                resource_type="project",
                resource_id=item.project_id,
                outcome="allow",
                metadata={"trace_id": pkg.retrieval_trace_id},
            )
            contexts.append(pkg.model_dump(mode="json"))
        return {"projects": contexts} if params.compare_project_ids else contexts[0]

    async def search_memories(self, caller: MCPCallerContext, params: SearchMemoriesInput) -> dict[str, Any]:
        scope = await self._authorize(caller, params.workspace_id, tool_name="search_memories")
        await self._require_target(scope, params.project_id, params.branch_id)
        hits = await self._rag.search_memories(
            scope,
            RetrievalRequest(
                project_id=params.project_id,
                branch_id=params.branch_id,
                query=params.query,
                top_k=params.top_k,
                categories=params.categories,
                source_providers=params.source_providers,
                include_other_branches=params.branch_id is None,
                include_descendants=params.include_descendants,
            ),
        )
        await self._audit(
            workspace_id=params.workspace_id,
            caller=caller,
            tool_name="search_memories",
            resource_type="project",
            resource_id=params.project_id,
            outcome="allow",
            metadata={"hit_count": len(hits)},
        )
        return {"hits": [h.model_dump(mode="json") for h in hits], "count": len(hits)}

    async def answer_from_memory(
        self, caller: MCPCallerContext, params: AnswerFromMemoryInput
    ) -> dict[str, Any]:
        scope = await self._authorize(caller, params.workspace_id, tool_name="answer_from_memory")
        result = await StrictMemoryService(self._db, self._rag).answer(
            scope, params.project_id, params.branch_id, params
        )
        refreshed = await self._authorize(
            caller, params.workspace_id, tool_name="answer_from_memory", rate_limit=False
        )
        if refreshed != scope:
            raise TenantIsolationError(
                "The workspace permissions changed during retrieval. Retry the request."
            )
        await self._audit(
            workspace_id=params.workspace_id,
            caller=caller,
            tool_name="answer_from_memory",
            resource_type="branch",
            resource_id=params.branch_id,
            outcome="allow",
            metadata={"answer_status": result.status},
        )
        return result.model_dump(mode="json")

    async def save_workflow_handoff(
        self, caller: MCPCallerContext, params: SaveWorkflowHandoffInput
    ) -> dict[str, Any]:
        return await self._workflow_handoff(caller, params)

    async def resume_workflow_handoff(
        self, caller: MCPCallerContext, params: ResumeWorkflowHandoffInput
    ) -> dict[str, Any]:
        return await self._workflow_handoff(caller, params)

    async def _workflow_handoff(
        self, caller: MCPCallerContext, params: SaveWorkflowHandoffInput | ResumeWorkflowHandoffInput
    ) -> dict[str, Any]:
        write = isinstance(params, SaveWorkflowHandoffInput)
        tool = "save_workflow_handoff" if write else "resume_workflow_handoff"
        scope = await self._authorize(caller, params.workspace_id, tool_name=tool, require_write=write)
        await self._require_target(scope, params.project_id, params.branch_id, write=write)
        service = HandoffService(self._db, StrictMemoryService(self._db, self._rag))
        try:
            async with asyncio.timeout(30):
                if isinstance(params, SaveWorkflowHandoffInput):
                    result = await service.save(scope, params.project_id, params.branch_id, params)
                else:
                    result = await service.resume(scope, params.project_id, params.branch_id, params)
        except ConcurrencyConflictError as exc:
            result = HandoffResult(status="needs_review", detail=str(exc))
        except (TimeoutError, PyMongoError):
            result = HandoffResult(status="unavailable", detail="Handoffs are temporarily unavailable.")
        if scope != await self._authorize(
            caller, params.workspace_id, tool_name=tool, require_write=write, rate_limit=False,
        ):
            raise TenantIsolationError("Workspace permissions changed. Retry the request.")
        await self._audit(
            workspace_id=params.workspace_id, caller=caller, tool_name=tool,
            resource_type="branch", resource_id=params.branch_id, outcome="allow",
            metadata={"status": result.status},
        )
        return result.model_dump(mode="json")

    async def get_memory(self, caller: MCPCallerContext, params: GetMemoryInput) -> dict[str, Any]:
        scope = await self._authorize(caller, params.workspace_id, tool_name="get_memory")
        mem = await self._visible_memory(scope, params.memory_id)
        if mem is None:
            return {"found": False, "memory": None}

        sources = (
            await self._db["memory_sources"]
            .find(
                scope.scoped_filter(
                    {
                        "memory_id": params.memory_id,
                        "project_id": mem["project_id"],
                        "memory_version": mem["version"],
                    }
                )
            )
            .limit(20)
            .to_list(length=20)
        )
        visible_sources = []
        for source in sources:
            conversation_id, message_id = source.get("conversation_id"), source.get("message_id")
            if conversation_id and not await self._conversation(scope, mem["project_id"], conversation_id):
                continue
            if message_id and not await self._db["messages"].find_one(
                {
                    **scope.scoped_filter({"_id": message_id, "project_id": mem["project_id"]}),
                    **self._branch_restriction(scope, "branch_id"),
                    "is_deleted": {"$ne": True},
                },
                {"_id": 1},
            ):
                continue
            visible_sources.append(source)
        await self._audit(
            workspace_id=params.workspace_id,
            caller=caller,
            tool_name="get_memory",
            resource_type="memory",
            resource_id=params.memory_id,
            outcome="allow",
        )
        return {
            "found": True,
            "memory": {
                "memory_id": mem["_id"],
                "project_id": mem["project_id"],
                "branch_id": mem.get("branch_id"),
                "category": mem["category"],
                "scope": mem["scope"],
                "title": mem["title"],
                "content": mem["content"],
                "version": mem["version"],
                "approval_status": mem["approval_status"],
                "source_provider": mem["source_provider"],
            },
            "sources": [
                {
                    "provider": s["provider"],
                    "origin": s["origin"],
                    "conversation_id": s.get("conversation_id"),
                }
                for s in visible_sources
            ],
        }

    async def _visible_memory(
        self,
        scope: TenantScope,
        memory_id: str,
        project: str | None = None,
    ) -> dict[str, Any] | None:
        identity = {"_id": memory_id}
        if project is not None:
            scope.assert_project_allowed(project)
            identity["project_id"] = project
        record = await self._db["memories"].find_one(
            {
                **scope.scoped_filter(identity),
                **self._branch_restriction(scope, "branch_id", include_shared=True),
                "approval_status": {"$nin": ["deleted", "revoked"]},
            }
        )
        if record is None or not await self._active_target(
            scope, record["project_id"], record.get("branch_id")
        ):
            return None
        conversation = record.get("conversation_id")
        if conversation and not await self._conversation(
            scope, record["project_id"], conversation, record.get("branch_id")
        ):
            return None
        return record

    async def get_memory_history(
        self, caller: MCPCallerContext, params: GetMemoryHistoryInput
    ) -> dict[str, Any]:
        scope = await self._authorize(caller, params.workspace_id, tool_name="get_memory_history")
        mem = await self._visible_memory(scope, params.memory_id)
        if mem is None:
            return {"found": False, "versions": []}

        versions = (
            await self._db["memory_versions"]
            .find(
                {
                    **scope.scoped_filter({"memory_id": params.memory_id, "project_id": mem["project_id"]}),
                    "approval_status": {"$nin": ["deleted", "revoked"]},
                }
            )
            .sort("version", -1)
            .limit(50)
            .to_list(length=50)
        )
        await self._audit(
            workspace_id=params.workspace_id,
            caller=caller,
            tool_name="get_memory_history",
            resource_type="memory",
            resource_id=params.memory_id,
            outcome="allow",
        )
        return {
            "found": True,
            "memory_id": params.memory_id,
            "versions": [
                {
                    "version": v["version"],
                    "approval_status": v["approval_status"],
                    "content": v["content"],
                    "change_reason": v.get("change_reason", ""),
                }
                for v in versions
            ],
        }

    async def record_interaction(
        self, caller: MCPCallerContext, params: RecordInteractionInput
    ) -> dict[str, Any]:
        scope = await self._authorize(
            caller, params.workspace_id, tool_name="record_interaction", require_write=True
        )
        await self._require_target(scope, params.project_id, params.branch_id, write=True)
        event_type = (
            IngestionEventType.ASSISTANT_RESPONSE
            if params.role == "assistant"
            else IngestionEventType.USER_PROMPT
        )
        res = await self._ingestion.ingest(
            scope,
            IngestionInput(
                workspace_id=params.workspace_id,
                project_id=params.project_id,
                branch_id=params.branch_id,
                conversation_id=params.conversation_id,
                provider=params.provider,
                origin=IngestionOrigin.NATIVE_OBSERVED,
                event_type=event_type,
                idempotency_key=params.idempotency_key,
                role=params.role,
                content=params.content,
                sequence_num=params.sequence_num,
                revision=params.revision,
                external_message_id=params.external_message_id,
            ),
        )
        await self._audit(
            workspace_id=params.workspace_id,
            caller=caller,
            tool_name="record_interaction",
            resource_type="ingestion_event",
            resource_id=res.ingestion_event_id,
            outcome="allow",
        )
        return res.model_dump(mode="json")

    async def propose_memory(self, caller: MCPCallerContext, params: ProposeMemoryInput) -> dict[str, Any]:
        scope = await self._authorize(
            caller, params.workspace_id, tool_name="propose_memory", require_write=True
        )
        if (
            params.scope in {MemoryScope.WORKSPACE, MemoryScope.PROJECT}
            and scope.allowed_branch_ids is not None
        ):
            raise TenantIsolationError("Shared memory proposals require project-wide branch access.")
        await self._require_target(scope, params.project_id, params.branch_id, write=True)
        if params.conversation_id and not await self._conversation(
            scope,
            params.project_id,
            params.conversation_id,
            params.branch_id,
        ):
            raise ReferentialIntegrityError("The requested conversation is unavailable.")
        norm = normalize_content(params.content)
        # MCP proposals ALWAYS enter as proposed (never auto-active)
        mem = MemoryDoc(
            workspace_id=params.workspace_id,
            project_id=params.project_id,
            branch_id=params.branch_id,
            conversation_id=params.conversation_id,
            category=params.category,
            scope=params.scope,
            title=params.title,
            content=norm,
            content_hash=compute_content_hash(norm),
            source_provider=params.provider,
            version=1,
            approval_status=MemoryStatus.PROPOSED,
            confidence=params.confidence,
            tags=params.tags,
        )
        src = MemorySourceDoc(
            workspace_id=params.workspace_id,
            project_id=params.project_id,
            memory_id=mem.id,
            memory_version=1,
            provider=params.provider,
            origin=IngestionOrigin.MANUAL_SUBMISSION,
            conversation_id=params.conversation_id,
            excerpt=norm[:500],
        )
        saved = await self._mem_repo.create_memory_with_version_and_source(
            scope, mem, src, change_reason=f"Proposed via MCP ({params.provider.value})"
        )
        await self._audit(
            workspace_id=params.workspace_id,
            caller=caller,
            tool_name="propose_memory",
            resource_type="memory",
            resource_id=saved.id,
            outcome="allow",
        )
        return {
            "memory_id": saved.id,
            "approval_status": saved.approval_status.value,
            "version": saved.version,
        }

    async def propose_decision_update(
        self, caller: MCPCallerContext, params: ProposeDecisionUpdateInput
    ) -> dict[str, Any]:
        scope = await self._authorize(
            caller, params.workspace_id, tool_name="propose_decision_update", require_write=True
        )
        await self._require_target(scope, params.project_id, params.branch_id, write=True)

        norm_stmt = normalize_content(params.statement)
        proposal = ProjectDecisionDoc(
            workspace_id=params.workspace_id,
            project_id=params.project_id,
            branch_id=params.branch_id,
            decision_key=params.decision_key,
            title=params.title,
            statement=norm_stmt,
            rationale=params.rationale,
            source_provider=params.provider,
            status=MemoryStatus.PENDING_REVIEW,
        )
        saved_prop, conflict = await self._mem_repo.propose_decision_update(scope, proposal)
        await self._audit(
            workspace_id=params.workspace_id,
            caller=caller,
            tool_name="propose_decision_update",
            resource_type="project_decision",
            resource_id=saved_prop.id,
            outcome="allow",
            metadata={"conflict_id": conflict.id if conflict else None},
        )
        return {
            "decision_id": saved_prop.id,
            "decision_key": saved_prop.decision_key,
            "status": saved_prop.status.value,
            "conflict_created": conflict is not None,
            "conflict_id": conflict.id if conflict else None,
        }

    async def report_conflict(self, caller: MCPCallerContext, params: ReportConflictInput) -> dict[str, Any]:
        scope = await self._authorize(
            caller, params.workspace_id, tool_name="report_conflict", require_write=True
        )
        await self._require_target(scope, params.project_id, params.branch_id, write=True)
        if params.existing_entity_type == "project_decision":
            existing = await self._db["project_decisions"].find_one(
                {
                    **scope.scoped_filter(
                        {"_id": params.existing_entity_id, "project_id": params.project_id}
                    ),
                    **self._branch_restriction(scope, "branch_id", include_shared=True),
                    "status": {"$nin": ["deleted", "revoked"]},
                }
            )
        else:
            existing = await self._visible_memory(scope, params.existing_entity_id, params.project_id)
        if (
            existing is None
            or not await self._active_target(scope, params.project_id, existing.get("branch_id"))
            or not await self._visible_memory(scope, params.candidate_memory_id, params.project_id)
        ):
            raise ReferentialIntegrityError("The conflict evidence is unavailable in the selected project.")

        conflict = ConflictDoc(
            workspace_id=params.workspace_id,
            project_id=params.project_id,
            branch_id=params.branch_id,
            existing_entity_type=params.existing_entity_type,
            existing_entity_id=params.existing_entity_id,
            candidate_memory_id=params.candidate_memory_id,
            reason=params.reason,
            severity=params.severity,
            status="open",
        )
        await self._db["conflicts"].insert_one(conflict.model_dump(by_alias=True))
        await self._audit(
            workspace_id=params.workspace_id,
            caller=caller,
            tool_name="report_conflict",
            resource_type="conflict",
            resource_id=conflict.id,
            outcome="allow",
        )
        return {"conflict_id": conflict.id, "status": conflict.status}

    async def create_handoff(self, caller: MCPCallerContext, params: CreateHandoffInput) -> dict[str, Any]:
        scope = await self._authorize(
            caller, params.workspace_id, tool_name="create_handoff", require_write=True
        )
        await self._require_target(scope, params.project_id, params.source_branch_id, write=True)
        await self._require_target(scope, params.project_id, params.target_branch_id, write=True)

        pkg = await self._rag.retrieve_context(
            scope,
            RetrievalRequest(
                project_id=params.project_id,
                branch_id=params.source_branch_id,
                query=params.summary,
                max_tokens=1500,
            ),
        )
        norm_summary = normalize_content(params.summary)
        handoff_mem = MemoryDoc(
            workspace_id=params.workspace_id,
            project_id=params.project_id,
            branch_id=params.target_branch_id,
            category=MemoryCategory.WORKING,
            scope=MemoryScope.BRANCH,
            title=f"Handoff {params.source_provider.value} -> {params.target_provider.value}",
            content=norm_summary,
            content_hash=compute_content_hash(norm_summary),
            source_provider=params.source_provider,
            version=1,
            approval_status=MemoryStatus.PROPOSED,
            tags=["handoff", params.source_provider.value, params.target_provider.value],
        )
        src = MemorySourceDoc(
            workspace_id=params.workspace_id,
            project_id=params.project_id,
            memory_id=handoff_mem.id,
            memory_version=1,
            provider=params.source_provider,
            origin=IngestionOrigin.MANUAL_SUBMISSION,
            excerpt=norm_summary[:500],
        )
        await self._mem_repo.create_memory_with_version_and_source(
            scope, handoff_mem, src, change_reason="Cross-platform handoff created via MCP"
        )
        await self._audit(
            workspace_id=params.workspace_id,
            caller=caller,
            tool_name="create_handoff",
            resource_type="branch",
            resource_id=params.target_branch_id,
            outcome="allow",
            metadata={"handoff_memory_id": handoff_mem.id},
        )
        return {
            "handoff_memory_id": handoff_mem.id,
            "target_branch_id": params.target_branch_id,
            "target_provider": params.target_provider.value,
            "open_questions": params.open_questions,
            "context_package": pkg.model_dump(mode="json"),
        }

    async def get_sync_status(self, caller: MCPCallerContext, params: GetSyncStatusInput) -> dict[str, Any]:
        scope = await self._authorize(caller, params.workspace_id, tool_name="get_sync_status")
        selection = None
        if params.project_id is not None:
            await self._require_target(scope, params.project_id, None)
            selection = {"project_id": params.project_id}
        job_filter = {**scope.scoped_filter(selection), **self._branch_restriction(scope, "branch_id")}
        statuses = ("queued", "running", "completed", "failed", "dead_letter")
        cursor = await self._db["sync_jobs"].aggregate(
            [
                {"$match": {**job_filter, "status": {"$in": list(statuses)}}},
                {"$group": {"_id": "$status", "count": {"$sum": 1}}},
            ]
        )
        totals = {row["_id"]: row["count"] for row in await cursor.to_list(length=len(statuses))}
        counts = {status: totals.get(status, 0) for status in statuses}
        await self._audit(
            workspace_id=params.workspace_id,
            caller=caller,
            tool_name="get_sync_status",
            resource_type="sync_job",
            resource_id=params.project_id or params.workspace_id,
            outcome="allow",
        )
        return {
            "workspace_id": params.workspace_id,
            "project_id": params.project_id,
            "job_counts": counts,
            "total_jobs": sum(counts.values()),
        }
