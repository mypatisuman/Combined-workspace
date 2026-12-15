"""Synchronous agent harness that checkpoints scoped retrieval in MongoDB."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from datetime import UTC, timedelta
from typing import Any, Literal

import httpx
from combined_ws_contracts.agents import (
    AgentCheckpoint,
    AgentRunDoc,
    AgentRunInput,
    AgentRunResult,
    GroundedAnswer,
)
from combined_ws_contracts.models import utc_now
from combined_ws_contracts.rag import ContextPackage, RetrievalRequest
from combined_ws_core.circuit_breaker import CircuitOpenError
from combined_ws_db.errors import ConcurrencyConflictError, ReferentialIntegrityError
from combined_ws_db.tenant_guard import TenantScope
from pydantic import ValidationError
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError

from combined_ws_rag.agent_planner import AgentPlanner
from combined_ws_rag.graph_routing import GraphRouter
from combined_ws_rag.grounded_answers import GroundedAnswerService
from combined_ws_rag.rag_engine import HierarchicalHybridRAGEngine

_DEADLINE_SECONDS = 25
_logger = logging.getLogger(__name__)


def scoped_request_id(prefix: str, scope: TenantScope, *parts: str) -> str:
    identity = json.dumps([scope.workspace_id, scope.actor_user_id, *parts])
    return f"{prefix}_{hashlib.sha256(identity.encode()).hexdigest()}"


class AgentRunService:
    def __init__(
        self,
        db: AsyncDatabase[dict[str, Any]],
        retrieval: HierarchicalHybridRAGEngine,
        planner: AgentPlanner | None = None,
        answerer: GroundedAnswerService | None = None,
    ) -> None:
        self._db = db
        self._retrieval = retrieval
        self.planner_available = planner is not None
        self._planner = planner
        self._answerer = answerer
        self._graph_router = GraphRouter(db, retrieval)
        self.answer_available = answerer is not None

    async def get(self, scope: TenantScope, project: str, branch: str, run_id: str) -> AgentRunDoc | None:
        scope.assert_project_allowed(project)
        scope.assert_branch_allowed(branch)
        query = scope.scoped_filter(
            {
                "_id": run_id,
                "project_id": project,
                "branch_id": branch,
                "actor_user_id": scope.actor_user_id,
            }
        )
        row = await self._db["agent_runs"].find_one(query)
        if row is None:
            return None
        run = AgentRunDoc.model_validate(row)
        created = run.created_at if run.created_at.tzinfo else run.created_at.replace(tzinfo=UTC)
        deadline = created + timedelta(seconds=_DEADLINE_SECONDS + 5)
        if run.status == "running" and utc_now() > deadline:
            await self._db["agent_runs"].update_one(
                {**query, "status": "running"},
                {"$set": {"status": "failed", "failure_code": "deadline_exceeded", "updated_at": utc_now()}},
            )
            row = await self._db["agent_runs"].find_one(query)
            return AgentRunDoc.model_validate(row) if row is not None else None
        return run

    async def run(
        self,
        scope: TenantScope,
        project: str,
        branch: str,
        body: AgentRunInput,
    ) -> AgentRunResult:
        scope.assert_project_allowed(project)
        scope.assert_branch_allowed(branch)
        if body.conversation_id and not await self._db["conversations"].find_one(
            scope.scoped_filter(
                {
                    "_id": body.conversation_id,
                    "project_id": project,
                    "branch_id": branch,
                    "status": "active",
                }
            )
        ):
            raise ReferentialIntegrityError("Active conversation not found in this branch.")

        hash_excludes = {"graph_routing", "handoff_memory_id"} if not body.graph_routing else set()
        run = AgentRunDoc(
            _id=scoped_request_id("run", scope, project, branch, str(body.request_id)),
            workspace_id=scope.workspace_id,
            project_id=project,
            branch_id=branch,
            actor_user_id=scope.actor_user_id,
            request_id=str(body.request_id),
            input_hash=hashlib.sha256(body.model_dump_json(exclude=hash_excludes).encode()).hexdigest(),
        )
        try:
            await self._db["agent_runs"].insert_one(run.model_dump(by_alias=True))
        except DuplicateKeyError:
            prior = await self.get(scope, project, branch, run.id)
            if prior is None or prior.input_hash != run.input_hash:
                raise ConcurrencyConflictError("Request ID is already in use for another run.") from None
            return AgentRunResult(run=prior.public_status(), contexts=[])

        active = scope.scoped_filter(
            {
                "_id": run.id,
                "project_id": project,
                "branch_id": branch,
                "actor_user_id": scope.actor_user_id,
                "status": "running",
            }
        )
        contexts: list[ContextPackage] = []
        answer = None
        refined_query = None
        try:
            async with asyncio.timeout(_DEADLINE_SECONDS):
                planner = self._planner if body.use_model_planner else None
                graph_budget = body.context_tokens // 2 if body.graph_routing else 0
                retrieval_budget = body.context_tokens - graph_budget
                request = RetrievalRequest(
                    project_id=project,
                    branch_id=branch,
                    conversation_id=body.conversation_id,
                    query=body.query,
                    include_descendants=body.include_descendants,
                    include_workspace_scope=False,
                    agentic=planner is None,
                    max_tokens=retrieval_budget if planner is None else retrieval_budget // 2,
                )
                first = await self._retrieval.retrieve_context(scope, request)
                await self._checkpoint(active, run, "retrieve", first)
                contexts.append(first)
                run.planner_outcome = "skipped"
                if planner is not None:
                    try:
                        async with asyncio.timeout(8):
                            action = await planner.plan(body.query, first)
                    except (TimeoutError, httpx.HTTPError, ValidationError, ValueError, CircuitOpenError):
                        run.planner_outcome = "unavailable"
                    else:
                        run.planner_outcome = "finish"
                        if (
                            action.action == "refine_query"
                            and action.query.casefold() != body.query.casefold()
                        ):
                            run.planner_outcome = "refine_query"
                            refined_query = action.query
                            refined = request.model_copy(update={"query": action.query})
                            second = await self._retrieval.retrieve_context(scope, refined)
                            await self._checkpoint(active, run, "refine_query", second)
                            contexts.append(second)
                if body.graph_routing:
                    run.graph, graph_contexts = await self._graph_router.route(
                        scope,
                        request,
                        contexts,
                        body.handoff_memory_id,
                        graph_budget,
                        refined_query,
                    )
                    if body.handoff_memory_id:
                        contexts = graph_contexts
                    else:
                        contexts.extend(graph_contexts)
                    if run.graph.relation in {"needs_clarification", "no_matching_evidence"}:
                        contexts = []
                if body.generate_answer and self._answerer is not None:
                    if run.graph and run.graph.relation in {"needs_clarification", "no_matching_evidence"}:
                        answer = GroundedAnswer(status="insufficient_evidence")
                    else:
                        answer = await self._answerer.answer(
                            scope,
                            body.query,
                            contexts,
                            body.conversation_id,
                            body.context_tokens,
                        )
        except TimeoutError:
            run.failure_code = "deadline_exceeded"
        except Exception as exc:
            _logger.warning("Agent run %s failed (%s)", run.id, type(exc).__name__)
            run.failure_code = "execution_failed"

        run.status = "failed" if run.failure_code else "completed"
        run.answer_status = answer.status if answer and not run.failure_code else None
        updated = await self._db["agent_runs"].update_one(
            active,
            {
                "$set": {
                    "status": run.status,
                    "planner_outcome": run.planner_outcome,
                    "failure_code": run.failure_code,
                    "answer_status": run.answer_status,
                    "graph": run.graph.model_dump() if run.graph else None,
                    "updated_at": utc_now(),
                }
            },
        )
        if not updated.matched_count:
            prior = await self.get(scope, project, branch, run.id)
            if prior is None:
                raise ConcurrencyConflictError("Agent checkpoint no longer exists.")
            return AgentRunResult(run=prior.public_status(), contexts=[])
        return AgentRunResult(
            run=run.public_status(),
            contexts=contexts if not run.failure_code else [],
            answer=answer if not run.failure_code else None,
            graph=run.graph if not run.failure_code else None,
        )

    async def _checkpoint(
        self,
        active: dict[str, Any],
        run: AgentRunDoc,
        action: Literal["retrieve", "refine_query"],
        context: ContextPackage,
    ) -> None:
        checkpoint = AgentCheckpoint(
            action=action,
            retrieval_trace_id=context.retrieval_trace_id,
            memory_versions=context.memory_versions,
            decision_versions={item.decision_id: item.version for item in context.approved_decisions},
        )
        updated = await self._db["agent_runs"].update_one(
            active,
            {
                "$push": {"checkpoints": checkpoint.model_dump()},
                "$set": {"updated_at": utc_now()},
            },
        )
        if not updated.matched_count:
            raise ConcurrencyConflictError("Agent run is no longer active.")
        run.checkpoints.append(checkpoint)
