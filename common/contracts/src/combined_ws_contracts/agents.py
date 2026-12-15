"""Agent run inputs, bounded planner actions, and durable checkpoint metadata."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from combined_ws_contracts.enums import ProviderType
from combined_ws_contracts.models import MongoDocumentModel, new_id
from combined_ws_contracts.rag import ContextPackage

ContextRelation = Literal["continuation", "related_new", "no_matching_evidence", "needs_clarification"]


class AgentRunInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    request_id: UUID
    query: str = Field(min_length=1, max_length=2000)
    conversation_id: str | None = Field(default=None, min_length=1, max_length=100)
    include_descendants: bool = False
    context_tokens: int = Field(default=3000, ge=800, le=8000)
    use_model_planner: bool = False
    generate_answer: bool = False
    graph_routing: bool = False
    handoff_memory_id: str | None = Field(default=None, min_length=1, max_length=100)

    @model_validator(mode="after")
    def validate_handoff(self) -> AgentRunInput:
        if self.handoff_memory_id and not self.graph_routing:
            raise ValueError("A handoff memory requires graph_routing.")
        return self


class GraphWorkerResult(BaseModel):
    branch_id: str | None
    memory_ids: list[str]


class GraphEdgeResult(BaseModel):
    edge_id: str
    source_memory_id: str
    target_memory_id: str
    relation_type: str


class GraphKnowledgeGrant(BaseModel):
    branch_id: str | None
    source_memory_id: str
    source_version: int
    node_ids: list[str]


class GraphRoutingResult(BaseModel):
    relation: ContextRelation
    reason: Literal[
        "verified_handoff", "ambiguous_reference", "unavailable_handoff",
        "matching_evidence", "no_verified_match",
    ]
    discovery_trace_id: str | None = None
    graph_trace_id: str | None = None
    workers: list[GraphWorkerResult] = Field(default_factory=list)
    edges: list[GraphEdgeResult] = Field(default_factory=list)
    knowledge_grants: list[GraphKnowledgeGrant] = Field(default_factory=list)


class AnswerCitation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    evidence_id: str
    quote: str


class AnswerSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    citations: list[AnswerCitation]


class GroundedPassage(BaseModel):
    source_type: Literal["memory", "decision"]
    source_id: str
    version: int
    branch_id: str | None
    quote: str


class GroundedAnswer(BaseModel):
    status: Literal["grounded", "insufficient_evidence", "unavailable"]
    passages: list[GroundedPassage] = Field(default_factory=list)
    input_bytes: int = 0
    omitted_evidence: int = 0
    unresolved_conflicts: bool = False


class StrictMemoryInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    query: str = Field(min_length=1, max_length=2000)
    handoff_memory_id: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9_-]{1,100}$")
    handoff_memory_version: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def validate_handoff_pair(self) -> StrictMemoryInput:
        if bool(self.handoff_memory_id) != bool(self.handoff_memory_version):
            raise ValueError("A handoff requires both its memory ID and version.")
        return self


class StrictMemoryPassage(GroundedPassage):
    provider: ProviderType
    source_refs: list[str] = Field(default_factory=list)


class StrictMemoryResult(BaseModel):
    status: Literal["grounded", "insufficient_evidence", "needs_clarification", "conflict", "unavailable"]
    workspace_id: str
    project_id: str
    branch_id: str
    passages: list[StrictMemoryPassage] = Field(default_factory=list)
    retrieval_trace_id: str | None = None
    detail: str


class PlannerAction(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    action: Literal["finish", "refine_query"]
    query: str

    @model_validator(mode="after")
    def validate_query(self) -> PlannerAction:
        if self.action == "finish" and self.query:
            raise ValueError("Finish must use an empty query.")
        if self.action == "refine_query" and not 1 <= len(self.query) <= 2000:
            raise ValueError("The follow-up query length must be between 1 and 2000 characters.")
        return self


class AgentCheckpoint(BaseModel):
    action: Literal["retrieve", "refine_query"]
    retrieval_trace_id: str
    memory_versions: dict[str, int]
    decision_versions: dict[str, int]


class AgentRunStatus(BaseModel):
    run_id: str
    project_id: str
    branch_id: str
    status: Literal["running", "completed", "failed"]
    steps_completed: int
    planner_outcome: Literal["skipped", "finish", "refine_query", "unavailable"] | None = None
    failure_code: Literal["execution_failed", "deadline_exceeded"] | None = None
    answer_status: Literal["grounded", "insufficient_evidence", "unavailable"] | None = None
    context_relation: ContextRelation | None = None


class AgentRunResult(BaseModel):
    run: AgentRunStatus
    contexts: list[ContextPackage]
    answer: GroundedAnswer | None = None
    graph: GraphRoutingResult | None = None


class AgentRunDoc(MongoDocumentModel):
    id: str = Field(default_factory=lambda: new_id("run"), alias="_id")
    workspace_id: str
    project_id: str
    branch_id: str
    actor_user_id: str
    request_id: str
    input_hash: str
    status: Literal["running", "completed", "failed"] = "running"
    planner_outcome: Literal["skipped", "finish", "refine_query", "unavailable"] | None = None
    failure_code: Literal["execution_failed", "deadline_exceeded"] | None = None
    checkpoints: list[AgentCheckpoint] = Field(default_factory=list, max_length=2)
    answer_status: Literal["grounded", "insufficient_evidence", "unavailable"] | None = None
    graph: GraphRoutingResult | None = None

    def public_status(self) -> AgentRunStatus:
        return AgentRunStatus(
            run_id=self.id,
            project_id=self.project_id,
            branch_id=self.branch_id,
            status=self.status,
            steps_completed=len(self.checkpoints),
            planner_outcome=self.planner_outcome,
            failure_code=self.failure_code,
            answer_status=self.answer_status,
            context_relation=self.graph.relation if self.graph else None,
        )
