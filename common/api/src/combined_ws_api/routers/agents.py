"""Authenticated agent harness and child branch creation endpoints."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from dataclasses import replace
from typing import Annotated, Any
from uuid import NAMESPACE_URL, UUID, uuid5

import httpx
from combined_ws_contracts.agents import (
    AgentRunInput,
    AgentRunResult,
    AgentRunStatus,
    StrictMemoryInput,
    StrictMemoryResult,
)
from combined_ws_contracts.enums import (
    IngestionOrigin,
    MemoryCategory,
    MemoryScope,
    MemoryStatus,
    ProviderType,
    WorkspaceRole,
)
from combined_ws_contracts.handoffs import (
    HandoffId,
    HandoffResult,
    ResumeHandoffInput,
    ReviewHandoffInput,
    SaveHandoffInput,
)
from combined_ws_contracts.models import (
    AuditLogDoc,
    BranchDoc,
    ConversationDoc,
    MemoryDoc,
    MemoryRelationshipDoc,
    MemorySourceDoc,
)
from combined_ws_db.errors import ConcurrencyConflictError, ReferentialIntegrityError, TenantIsolationError
from combined_ws_db.repositories.domain import ConversationRepository, HierarchyRepository, MemoryRepository
from combined_ws_db.tenant_guard import TenantScope
from combined_ws_db.transactions import mongo_transaction
from combined_ws_mcp.access import ResourceId, authenticate
from combined_ws_mcp.gateway.rate_limit import RateLimitExceededError
from combined_ws_rag.agent_runs import AgentRunService, scoped_request_id
from combined_ws_rag.handoffs import HandoffService
from combined_ws_rag.knowledge_aliases import KnowledgeAlias, KnowledgeAliases
from combined_ws_rag.knowledge_chunks import KnowledgeChunk, KnowledgeChunks
from combined_ws_rag.knowledge_graph import KnowledgeGraph, KnowledgeGraphBatch, KnowledgeProjection
from combined_ws_rag.knowledge_graph_review import ClaimExtractor, KnowledgeGraphReview, ReviewDecision
from combined_ws_rag.strict_memory import StrictMemoryService
from combined_ws_rag.swarm import SwarmService
from combined_ws_rag.workflow_events import channel_name, subscribe, wait_for_notification
from fastapi import APIRouter, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError, PyMongoError
from starlette.requests import HTTPConnection

router = APIRouter(tags=["agents"])
_BRANCHES = "/api/v1/workspaces/{workspace}/projects/{project}/branches"
_BRANCH = _BRANCHES + "/{branch}"
_PROJECT = "/api/v1/workspaces/{workspace}/projects/{project}"


async def _authorize(
    request: HTTPConnection,
    workspace: str,
    project: str,
    branch: str | None,
    *,
    write: bool = False,
    bearer_token: str | None = None,
) -> tuple[AsyncDatabase[dict[str, Any]], TenantScope]:
    caller = await authenticate(request, write, bearer_token)
    db: AsyncDatabase[dict[str, Any]] = request.app.state.agent_db
    member = await db["workspace_members"].find_one(
        {
            "workspace_id": workspace,
            "user_id": caller.user_id,
            "status": "active",
        }
    )
    if not member:
        raise HTTPException(403, "Project branch access is required.")
    if not await db["workspaces"].find_one({"_id": workspace, "is_archived": {"$ne": True}}):
        raise HTTPException(404, "Active workspace not found.")
    projects = member.get("allowed_project_ids")
    branches = member.get("allowed_branch_ids")
    scope = TenantScope(
        caller.user_id,
        workspace,
        WorkspaceRole(member["role"]),
        frozenset(projects) if projects is not None else None,
        frozenset(branches) if branches is not None else None,
    )
    try:
        scope.assert_project_allowed(project)
        if branch is not None:
            scope.assert_branch_allowed(branch)
        if write:
            scope.assert_write_role()
    except TenantIsolationError as exc:
        raise HTTPException(403, "Project branch access is required.") from exc
    if not await db["projects"].find_one({"_id": project, "workspace_id": workspace, "status": "active"}):
        raise HTTPException(404, "Active project not found.")
    if branch is not None and not await db["branches"].find_one(
        scope.scoped_filter(
            {
                "_id": branch,
                "project_id": project,
                "status": "active",
            }
        )
    ):
        raise HTTPException(404, "Active branch not found in this project.")
    return db, scope


@router.post(_BRANCH + "/answer-from-memory")
async def answer_from_memory(
    request: Request, workspace: ResourceId, project: ResourceId, branch: ResourceId, body: StrictMemoryInput,
) -> StrictMemoryResult:
    _, scope = await _authorize(request, workspace, project, branch)
    service: StrictMemoryService = request.app.state.strict_memory
    try:
        await request.app.state.agent_rate_limiter.acheck(f"{workspace}:{scope.actor_user_id}")
        result = await service.answer(scope, project, branch, body)
    except RateLimitExceededError as exc:
        raise HTTPException(429, "Agent run rate limit reached.") from exc
    except ReferentialIntegrityError as exc:
        raise HTTPException(404, str(exc)) from exc
    _, current = await _authorize(request, workspace, project, branch)
    if current != scope:
        raise HTTPException(403, "Project branch permissions changed during the run.")
    return result


async def _handoff(
    request: Request, workspace: str, project: str, branch: str,
    body: SaveHandoffInput | ReviewHandoffInput | ResumeHandoffInput,
    *,
    drafts: bool = False,
) -> HandoffResult:
    write = drafts or not isinstance(body, ResumeHandoffInput)
    db, scope = await _authorize(request, workspace, project, branch, write=write)
    service = HandoffService(db, request.app.state.strict_memory)
    try:
        await request.app.state.agent_rate_limiter.acheck(f"handoff:{workspace}:{scope.actor_user_id}")
        async with asyncio.timeout(30):
            if isinstance(body, SaveHandoffInput):
                result = await service.save(scope, project, branch, body)
            elif isinstance(body, ReviewHandoffInput):
                result = await service.review(scope, project, branch, body)
            else:
                result = await service.resume(scope, project, branch, body, drafts=drafts)
    except RateLimitExceededError as exc:
        raise HTTPException(429, "Handoff rate limit reached.") from exc
    except TenantIsolationError as exc:
        raise HTTPException(403, "Project branch access is required.") from exc
    except ReferentialIntegrityError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ConcurrencyConflictError as exc:
        raise HTTPException(409, str(exc)) from exc
    except (TimeoutError, PyMongoError):
        return HandoffResult(
            status="unavailable", detail="Handoffs are temporarily unavailable. Try again shortly."
        )
    _, current = await _authorize(request, workspace, project, branch, write=write)
    if current != scope:
        raise HTTPException(403, "Project branch permissions changed during the request.")
    audit = AuditLogDoc(
        workspace_id=workspace, actor_user_id=scope.actor_user_id, action=f"handoff.{type(body).__name__}",
        resource_type="branch", resource_id=branch, outcome="allow", metadata={"status": result.status},
    )
    await db["audit_logs"].insert_one(audit.model_dump(by_alias=True))
    return result


@router.post(_BRANCH + "/handoffs")
async def save_handoff(
    request: Request, workspace: ResourceId, project: ResourceId, branch: ResourceId, body: SaveHandoffInput,
) -> HandoffResult:
    return await _handoff(request, workspace, project, branch, body)


@router.post(_BRANCH + "/handoffs/review")
async def review_handoff(
    request: Request, workspace: ResourceId, project: ResourceId, branch: ResourceId,
    body: ReviewHandoffInput,
) -> HandoffResult:
    return await _handoff(request, workspace, project, branch, body)


@router.post(_BRANCH + "/handoffs/resume")
async def resume_handoff(
    request: Request, workspace: ResourceId, project: ResourceId, branch: ResourceId,
    body: ResumeHandoffInput,
) -> HandoffResult:
    return await _handoff(request, workspace, project, branch, body)


@router.post(_BRANCH + "/handoffs/drafts")
async def preview_draft_handoffs(
    request: Request, workspace: ResourceId, project: ResourceId, branch: ResourceId,
    body: ResumeHandoffInput,
) -> HandoffResult:
    return await _handoff(request, workspace, project, branch, body, drafts=True)


@router.post(_BRANCH + "/agent-runs")
async def run_agent(
    request: Request,
    workspace: ResourceId,
    project: ResourceId,
    branch: ResourceId,
    body: AgentRunInput,
) -> AgentRunResult:
    _, scope = await _authorize(request, workspace, project, branch)
    service: AgentRunService = request.app.state.agent_runs
    if body.use_model_planner and not service.planner_available:
        raise HTTPException(503, "An agent planner has not been configured.")
    if body.generate_answer and not service.answer_available:
        raise HTTPException(503, "A grounded answer model has not been configured.")
    try:
        await request.app.state.agent_rate_limiter.acheck(f"{workspace}:{scope.actor_user_id}")
        result = await service.run(scope, project, branch, body)
    except RateLimitExceededError as exc:
        raise HTTPException(429, "Agent run rate limit reached.") from exc
    except ReferentialIntegrityError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ConcurrencyConflictError as exc:
        raise HTTPException(409, str(exc)) from exc
    _, current = await _authorize(request, workspace, project, branch)
    if current != scope:
        raise HTTPException(403, "Project branch permissions changed during the run.")
    return result


@router.get(_BRANCH + "/agent-runs/{run_id}")
async def get_agent_run(
    request: Request,
    workspace: ResourceId,
    project: ResourceId,
    branch: ResourceId,
    run_id: ResourceId,
) -> AgentRunStatus:
    _, scope = await _authorize(request, workspace, project, branch)
    service: AgentRunService = request.app.state.agent_runs
    run = await service.get(scope, project, branch, run_id)
    if run is None:
        raise HTTPException(404, "Agent run not found.")
    return run.public_status()


class WorkflowInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    use_model_planner: bool = False


_WORKFLOW = _BRANCH + "/agent-runs/{run_id}/workflow"


@router.get(_WORKFLOW + "/events")
async def workflow_event_page(
    request: Request,
    workspace: ResourceId,
    project: ResourceId,
    branch: ResourceId,
    run_id: ResourceId,
    after: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, Any]:
    db, scope = await _authorize(request, workspace, project, branch)
    try:
        return await SwarmService(db).events(scope, project, branch, run_id, after)
    except ReferentialIntegrityError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.websocket(_WORKFLOW + "/events/ws")
async def workflow_event_socket(
    websocket: WebSocket,
    workspace: ResourceId,
    project: ResourceId,
    branch: ResourceId,
    run_id: ResourceId,
    after: Annotated[int, Query(ge=0)] = 0,
) -> None:
    settings = websocket.app.state.settings
    origin = websocket.headers.get("origin")
    if origin and origin not in settings.cors_origin_list:
        await websocket.close(code=1008)
        return
    await websocket.accept()
    waiter = None
    try:
        token = None
        if not websocket.headers.get("authorization"):
            async with asyncio.timeout(5):
                frame = await websocket.receive()
            if frame["type"] == "websocket.disconnect":
                return
            message = frame.get("text")
            if not isinstance(message, str) or len(message) > 4096:
                await websocket.close(code=1008)
                return
            hello = json.loads(message)
            if not isinstance(hello, dict) or not isinstance(hello.get("token"), str):
                await websocket.close(code=1008)
                return
            token = hello["token"]
        _, scope = await _authorize(websocket, workspace, project, branch, bearer_token=token)
        await websocket.app.state.agent_rate_limiter.acheck(f"{workspace}:{scope.actor_user_id}")
        redis = websocket.app.state.redis.connect() if settings.workflow_pubsub_enabled else None
        channel = channel_name(settings.workflow_event_namespace, workspace, run_id)
        first = True
        waiter = asyncio.create_task(websocket.receive())
        async with subscribe(redis, channel) as subscription:
            while not waiter.done():
                db, current = await _authorize(websocket, workspace, project, branch, bearer_token=token)
                page = await SwarmService(db).events(current, project, branch, run_id, after)
                if first or page["events"] or page["reset"]:
                    await websocket.send_json(jsonable_encoder(page))
                after, first = page["cursor"], False
                if page["status"] in {"completed", "cancelled"}:
                    await websocket.close(code=1000)
                    return
                wakeup = asyncio.create_task(wait_for_notification(subscription))
                try:
                    await asyncio.wait({waiter, wakeup}, return_when=asyncio.FIRST_COMPLETED)
                finally:
                    wakeup.cancel()
                    await asyncio.gather(wakeup, return_exceptions=True)
        if waiter.result()["type"] != "websocket.disconnect":
            await websocket.close(code=1008)
    except WebSocketDisconnect:
        pass
    except (HTTPException, ReferentialIntegrityError, RateLimitExceededError, TimeoutError, ValueError):
        await websocket.close(code=1008)
    finally:
        if waiter is not None:
            waiter.cancel()
            await asyncio.gather(waiter, return_exceptions=True)


@router.post(_WORKFLOW)
async def create_workflow(
    request: Request,
    workspace: ResourceId,
    project: ResourceId,
    branch: ResourceId,
    run_id: ResourceId,
    body: WorkflowInput,
) -> dict[str, Any]:
    db, scope = await _authorize(request, workspace, project, branch)
    model = request.app.state.workflow_planner if body.use_model_planner else None
    if body.use_model_planner and model is None:
        raise HTTPException(503, "A workflow planner has not been configured.")
    service = SwarmService(db)
    try:
        await request.app.state.agent_rate_limiter.acheck(f"{workspace}:{scope.actor_user_id}")
        await service.create(scope, project, branch, run_id, model)
    except RateLimitExceededError as exc:
        raise HTTPException(429, "Workflow rate limit reached.") from exc
    except ReferentialIntegrityError as exc:
        raise HTTPException(404, str(exc)) from exc
    except (TimeoutError, httpx.HTTPError, ValueError) as exc:
        raise HTTPException(502, "The planner could not produce a valid workflow.") from exc
    _, current = await _authorize(request, workspace, project, branch)
    return await service.status(current, project, branch, run_id)


@router.get(_WORKFLOW)
async def get_workflow(
    request: Request,
    workspace: ResourceId,
    project: ResourceId,
    branch: ResourceId,
    run_id: ResourceId,
) -> dict[str, Any]:
    db, scope = await _authorize(request, workspace, project, branch)
    try:
        return await SwarmService(db).status(scope, project, branch, run_id)
    except ReferentialIntegrityError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post(_WORKFLOW + "/advance")
async def advance_workflow(
    request: Request,
    workspace: ResourceId,
    project: ResourceId,
    branch: ResourceId,
    run_id: ResourceId,
) -> dict[str, Any]:
    db, scope = await _authorize(request, workspace, project, branch)
    service = SwarmService(db)
    try:
        await service.advance(scope, project, branch, run_id)
    except ReferentialIntegrityError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ConcurrencyConflictError as exc:
        raise HTTPException(409, str(exc)) from exc
    except TimeoutError as exc:
        raise HTTPException(504, "The workflow remains queued for the next attempt.") from exc
    _, current = await _authorize(request, workspace, project, branch)
    return await service.status(current, project, branch, run_id)


@router.post(_WORKFLOW + "/cancel")
async def cancel_workflow(
    request: Request,
    workspace: ResourceId,
    project: ResourceId,
    branch: ResourceId,
    run_id: ResourceId,
) -> dict[str, Any]:
    db, scope = await _authorize(request, workspace, project, branch)
    service = SwarmService(db)
    await service.cancel(scope, project, branch, run_id)
    try:
        return await service.status(scope, project, branch, run_id)
    except ReferentialIntegrityError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post(_WORKFLOW + "/propose-memory")
async def propose_workflow_memory(
    request: Request,
    workspace: ResourceId,
    project: ResourceId,
    branch: ResourceId,
    run_id: ResourceId,
) -> dict[str, Any]:
    db, scope = await _authorize(request, workspace, project, branch, write=True)
    try:
        workflow = await SwarmService(db).status(scope, project, branch, run_id)
    except ReferentialIntegrityError as exc:
        raise HTTPException(404, str(exc)) from exc
    findings = workflow["review"]["findings"]
    if not findings:
        raise HTTPException(409, "A completed workflow with current cited findings is required.")
    content = "\n".join(dict.fromkeys(item["excerpt"] for item in findings))
    content_hash = hashlib.sha256(content.encode()).hexdigest()
    sources = sorted({(item["source_id"], item["source_version"]) for item in findings})
    provenance = ", ".join(f"{item}@{version}" for item, version in sources)
    memory_id = scoped_request_id("mem", scope, project, branch, run_id, content_hash, provenance)
    record = MemoryDoc(
        _id=memory_id,
        workspace_id=workspace,
        project_id=project,
        branch_id=branch,
        category=MemoryCategory.BRANCH,
        scope=MemoryScope.BRANCH,
        title="Agent workflow findings",
        content=content,
        content_hash=content_hash,
        source_provider=ProviderType.OTHER,
        approval_status=MemoryStatus.PROPOSED,
    )
    source = MemorySourceDoc(
        workspace_id=workspace,
        project_id=project,
        memory_id=memory_id,
        memory_version=1,
        provider=ProviderType.OTHER,
        origin=IngestionOrigin.MANUAL_SUBMISSION,
        excerpt=f"Workflow {run_id}; sources {provenance}",
    )
    repository = MemoryRepository(db)
    async with mongo_transaction(request.app.state.artifact_client) as session:
        existing = await db["memories"].find_one(
            scope.scoped_filter(
                {
                    "_id": memory_id,
                    "project_id": project,
                    "branch_id": branch,
                }
            ),
            session=session,
        )
        if existing is None:
            for source_id, version in sources:
                if not await db["memories"].find_one(
                    scope.scoped_filter(
                        {
                            "_id": source_id,
                            "project_id": project,
                            "version": version,
                            "approval_status": "active",
                        }
                    ),
                    session=session,
                ):
                    raise HTTPException(409, "A workflow source changed before the proposal could be saved.")
            await repository.create_memory_with_version_and_source(
                scope,
                record,
                source,
                change_reason="Workflow evidence proposal",
                session=session,
            )
            for source_id, _ in sources:
                await repository.create_relationship(
                    scope,
                    MemoryRelationshipDoc(
                        workspace_id=workspace,
                        project_id=project,
                        source_memory_id=memory_id,
                        target_memory_id=source_id,
                        relation_type="derived_from",
                        created_by_user_id=scope.actor_user_id,
                    ),
                    session=session,
                )
        return {
            "memory_id": memory_id,
            "status": existing["approval_status"] if existing else record.approval_status,
        }


class CreateBranchInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    request_id: UUID
    name: str = Field(min_length=1, max_length=120)


@router.post(_WORKFLOW + "/approve-branch")
async def approve_workflow_branch(
    request: Request,
    workspace: ResourceId,
    project: ResourceId,
    branch: ResourceId,
    run_id: ResourceId,
) -> dict[str, Any]:
    db, scope = await _authorize(request, workspace, project, branch, write=True)
    try:
        scope.assert_admin_role()
        workflow = await SwarmService(db).status(scope, project, branch, run_id)
    except TenantIsolationError as exc:
        raise HTTPException(403, "An administrator must approve this branch.") from exc
    except ReferentialIntegrityError as exc:
        raise HTTPException(404, str(exc)) from exc
    name = workflow["branch_proposal"]
    if not name or workflow["status"] != "completed" or workflow["review"]["status"] != "grounded":
        raise HTTPException(
            409, "A completed workflow with current evidence and a branch proposal is required."
        )
    result = await _create_branch(
        request,
        workspace,
        project,
        branch,
        CreateBranchInput(request_id=uuid5(NAMESPACE_URL, f"combined-ws-workflow:{run_id}"), name=name),
    )
    return result.model_dump()


class RebuildKnowledgeGraphInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    after: str | None = Field(default=None, min_length=1, max_length=100)
    limit: int = Field(default=25, ge=1, le=100)


class ConversationChunkInput(BaseModel):
    after: int = Field(default=-1, ge=-1)


_CONVERSATION_GRAPH = _BRANCH + "/conversations/{conversation}/knowledge-chunks"


@router.post(_CONVERSATION_GRAPH)
async def summarize_conversation_chunk(
    request: Request,
    workspace: ResourceId,
    project: ResourceId,
    branch: ResourceId,
    conversation: ResourceId,
    body: ConversationChunkInput,
) -> KnowledgeChunk:
    db, scope = await _authorize(request, workspace, project, branch, write=True)
    await _require_conversation(db, scope, project, branch, conversation)
    return await KnowledgeChunks(db).build_conversation(scope, project, branch, conversation, body.after)


@router.get(_CONVERSATION_GRAPH)
async def get_conversation_chunks(
    request: Request,
    workspace: ResourceId,
    project: ResourceId,
    branch: ResourceId,
    conversation: ResourceId,
    limit: Annotated[int, Query(ge=1, le=30)] = 8,
) -> list[KnowledgeChunk]:
    db, scope = await _authorize(request, workspace, project, branch)
    await _require_conversation(db, scope, project, branch, conversation)
    return await KnowledgeChunks(db).conversation_windows(scope, project, branch, conversation, limit)


async def _require_conversation(
    db: AsyncDatabase[dict[str, Any]],
    scope: TenantScope,
    project: str,
    branch: str,
    conversation: str,
) -> None:
    if not await db["conversations"].find_one(
        scope.scoped_filter(
            {
                "_id": conversation,
                "project_id": project,
                "branch_id": branch,
                "status": "active",
            }
        )
    ):
        raise HTTPException(404, "Active conversation not found.")


@router.post(_BRANCH + "/knowledge-graph/rebuild")
async def rebuild_knowledge_graph(
    request: Request,
    workspace: ResourceId,
    project: ResourceId,
    branch: ResourceId,
    body: RebuildKnowledgeGraphInput,
) -> KnowledgeGraphBatch:
    db, scope = await _authorize(request, workspace, project, branch, write=True)
    return await KnowledgeGraph(db).rebuild(scope, project, branch, body.after, body.limit)


@router.get(_BRANCH + "/knowledge-graph")
async def get_knowledge_graph(
    request: Request,
    workspace: ResourceId,
    project: ResourceId,
    branch: ResourceId,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> list[KnowledgeProjection]:
    db, scope = await _authorize(request, workspace, project, branch)
    branch_scope = replace(scope, allowed_branch_ids=frozenset({branch}))
    return await KnowledgeGraph(db).current(branch_scope, project, {}, limit)


@router.get(_PROJECT + "/knowledge-graph")
async def get_project_knowledge_graph(
    request: Request,
    workspace: ResourceId,
    project: ResourceId,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
) -> list[KnowledgeProjection]:
    db, scope = await _authorize(request, workspace, project, None)
    if scope.allowed_branch_ids is not None:
        raise HTTPException(403, "Project-wide branch access is required to inspect project sources.")
    return await KnowledgeGraph(db).current(scope, project, {"branch_id": None}, limit)


@router.post(_PROJECT + "/knowledge-graph/aliases")
async def approve_graph_alias(
    request: Request,
    workspace: ResourceId,
    project: ResourceId,
    body: KnowledgeAlias,
) -> KnowledgeAlias:
    db, scope = await _authorize(request, workspace, project, None, write=True)
    try:
        return await KnowledgeAliases(db).create(scope, project, body)
    except TenantIsolationError as exc:
        raise HTTPException(403, "An administrator must review concept aliases.") from exc
    except ReferentialIntegrityError as exc:
        raise HTTPException(422, str(exc)) from exc
    except ConcurrencyConflictError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get(_PROJECT + "/knowledge-graph/aliases")
async def get_graph_aliases(
    request: Request,
    workspace: ResourceId,
    project: ResourceId,
) -> list[KnowledgeAlias]:
    db, scope = await _authorize(request, workspace, project, None)
    return await KnowledgeAliases(db).current(scope, project)


@router.post(_BRANCH + "/knowledge-graph/memories/{memory}/propose")
async def propose_knowledge_claims(
    request: Request,
    workspace: ResourceId,
    project: ResourceId,
    branch: ResourceId,
    memory: ResourceId,
) -> dict:
    db, scope = await _authorize(request, workspace, project, branch, write=True)
    extractor: ClaimExtractor | None = request.app.state.claim_extractor
    if extractor is None:
        raise HTTPException(503, "A graph extraction model has not been configured.")
    review = KnowledgeGraphReview(db)
    source = await review.source(scope, project, branch, memory)
    if not source:
        raise HTTPException(404, "Approved memory not found.")
    try:
        await request.app.state.agent_rate_limiter.acheck(f"{workspace}:{scope.actor_user_id}")
        result = await review.propose(source, extractor, scope.actor_user_id)
    except RateLimitExceededError as exc:
        raise HTTPException(429, "Graph extraction rate limit reached.") from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(502, "Graph extraction could not produce a proposal.") from exc
    _, current = await _authorize(request, workspace, project, branch, write=True)
    latest = await review.source(current, project, branch, memory)
    if not latest or latest["version"] != source["version"]:
        raise HTTPException(409, "The source changed during extraction.")
    return result or {"status": "no_supported_claims", "claims": []}


@router.post(_BRANCH + "/knowledge-graph/memories/{memory}/review")
async def review_knowledge_claims(
    request: Request,
    workspace: ResourceId,
    project: ResourceId,
    branch: ResourceId,
    memory: ResourceId,
    body: ReviewDecision,
) -> dict:
    db, scope = await _authorize(request, workspace, project, branch, write=True)
    try:
        scope.assert_admin_role()
    except TenantIsolationError as exc:
        raise HTTPException(403, "An administrator must review graph claims.") from exc
    service = KnowledgeGraphReview(db)
    source = await service.source(scope, project, branch, memory)
    if not source or source["version"] != body.source_version:
        raise HTTPException(409, "The approved source version is unavailable.")
    result = await service.decide(source, body, scope.actor_user_id)
    if result is None:
        raise HTTPException(409, "No matching proposal can take that decision.")
    return result


@router.get(_BRANCH + "/knowledge-graph/memories/{memory}/review")
async def get_knowledge_claim_proposal(
    request: Request,
    workspace: ResourceId,
    project: ResourceId,
    branch: ResourceId,
    memory: ResourceId,
) -> dict:
    db, scope = await _authorize(request, workspace, project, branch, write=True)
    service = KnowledgeGraphReview(db)
    source = await service.source(scope, project, branch, memory)
    result = await service.get(source) if source else None
    if result is None:
        raise HTTPException(404, "No proposal found for the current approved memory.")
    return result


class CreateBranchResult(BaseModel):
    branch_id: str
    name: str
    parent_branch_id: str | None
    ancestor_ids: list[str]
    depth: int


class ChatInstanceResult(CreateBranchResult):
    conversation_id: str
    handoff_id: str | None = None


class CreateChatInstanceInput(CreateBranchInput):
    handoff_id: HandoffId | None = None
    parent_conversation_id: HandoffId | None = None


@router.post(_BRANCHES)
async def create_root_branch(
    request: Request,
    workspace: ResourceId,
    project: ResourceId,
    body: CreateBranchInput,
) -> CreateBranchResult:
    return await _create_branch(request, workspace, project, None, body)


@router.post(_BRANCH + "/split")
async def split_branch(
    request: Request,
    workspace: ResourceId,
    project: ResourceId,
    branch: ResourceId,
    body: CreateBranchInput,
) -> CreateBranchResult:
    return await _create_branch(request, workspace, project, branch, body)


@router.post(_BRANCH + "/new-chat")
async def create_chat_instance(
    request: Request,
    workspace: ResourceId,
    project: ResourceId,
    branch: ResourceId,
    body: CreateChatInstanceInput,
) -> ChatInstanceResult:
    db, scope = await _authorize(request, workspace, project, branch, write=True)
    if body.handoff_id:
        handoff = await _handoff(
            request, workspace, project, branch,
            ResumeHandoffInput(handoff_id=body.handoff_id, conversation_id=body.parent_conversation_id),
        )
        if handoff.status != "ready":
            raise HTTPException(503 if handoff.status == "unavailable" else 409, handoff.detail)
    conversation_id = scoped_request_id("conv", scope, project, branch, str(body.request_id))
    child = await _persist_branch(
        db, scope, project, branch, body, chat_instance_id=conversation_id, handoff_id=body.handoff_id,
    )
    conversation = ConversationDoc(
        _id=conversation_id,
        workspace_id=workspace,
        project_id=project,
        branch_id=child.branch_id,
        title=child.name,
        origin=IngestionOrigin.API_CONTROLLED,
    )
    try:
        await ConversationRepository(db).create_conversation(scope, conversation)
    except DuplicateKeyError as exc:
        existing = await db["conversations"].find_one(
            scope.scoped_filter(
                {
                    "_id": conversation_id,
                    "project_id": project,
                    "branch_id": child.branch_id,
                    "status": "active",
                }
            )
        )
        if existing is None:
            raise HTTPException(409, "This chat instance is unavailable.") from exc
    except ReferentialIntegrityError as exc:
        raise HTTPException(409, str(exc)) from exc
    return ChatInstanceResult(
        **child.model_dump(), conversation_id=conversation_id, handoff_id=body.handoff_id,
    )


async def _create_branch(
    request: Request,
    workspace: str,
    project: str,
    parent: str | None,
    body: CreateBranchInput,
) -> CreateBranchResult:
    db, scope = await _authorize(request, workspace, project, parent, write=True)
    return await _persist_branch(db, scope, project, parent, body)


async def _persist_branch(
    db: AsyncDatabase[dict[str, Any]],
    scope: TenantScope,
    project: str,
    parent: str | None,
    body: CreateBranchInput,
    *,
    chat_instance_id: str | None = None,
    handoff_id: str | None = None,
) -> CreateBranchResult:
    # A branch-restricted actor cannot grant themselves access to a new child.
    if scope.allowed_branch_ids is not None:
        raise HTTPException(403, "Project-wide branch access is required to create a branch.")
    slug = re.sub(r"[^a-z0-9]+", "-", body.name.lower()).strip("-")[:80]
    if not slug:
        slug = hashlib.sha256(body.name.encode()).hexdigest()[:20]
    child = BranchDoc(
        _id=scoped_request_id("br", scope, project, parent or "", str(body.request_id)),
        workspace_id=scope.workspace_id,
        project_id=project,
        name=body.name,
        slug=slug,
        parent_branch_id=parent,
        chat_instance_id=chat_instance_id,
        handoff_id=handoff_id,
    )
    try:
        record = await HierarchyRepository(db).create_branch(scope, child)
    except DuplicateKeyError as exc:
        existing = await db["branches"].find_one(
            scope.scoped_filter(
                {
                    "_id": child.id,
                    "project_id": project,
                    "parent_branch_id": parent,
                    "status": "active",
                }
            )
        )
        if (
            existing
            and existing["name"] == child.name
            and existing.get("chat_instance_id") == chat_instance_id
            and existing.get("handoff_id") == handoff_id
        ):
            record = BranchDoc.model_validate(existing)
        else:
            raise HTTPException(409, "The branch name or request ID is already in use.") from exc
    except ReferentialIntegrityError as exc:
        raise HTTPException(409, str(exc)) from exc
    return CreateBranchResult(
        branch_id=record.id,
        name=record.name,
        parent_branch_id=parent,
        ancestor_ids=record.ancestor_ids,
        depth=record.depth,
    )
