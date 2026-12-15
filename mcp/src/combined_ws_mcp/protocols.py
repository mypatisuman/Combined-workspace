"""Strict schemas and gateway protocol separating MCP transport from domain services."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, Protocol

from combined_ws_contracts.agents import StrictMemoryInput
from combined_ws_contracts.enums import MemoryCategory, MemoryScope, ProviderType
from combined_ws_contracts.handoffs import HandoffId, ResumeHandoffInput, SaveHandoffInput
from pydantic import BaseModel, ConfigDict, Field, model_validator


@dataclass(frozen=True)
class MCPCallerContext:
    """Verified caller identity derived exclusively from OAuth 2.1 Bearer claims."""

    actor_user_id: str
    client_id: str
    scopes: frozenset[str]
    token_jti: str


class StrictToolInput(BaseModel):
    """Base input schema rejecting unknown fields (including forged user_id parameters)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ListWorkspacesInput(StrictToolInput):
    pass


class ListProjectsInput(StrictToolInput):
    workspace_id: str = Field(min_length=1)


class ListBranchesInput(StrictToolInput):
    workspace_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)


class GetProjectContextInput(StrictToolInput):
    workspace_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    query: str = Field(default="project architecture decisions requirements constraints", max_length=2000)
    max_tokens: int = Field(default=3000, ge=200, le=16000)


class GetBranchContextInput(StrictToolInput):
    workspace_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    branch_id: str = Field(min_length=1)
    query: str = Field(default="active branch context decisions and dependencies", max_length=2000)
    max_tokens: int = Field(default=3000, ge=200, le=16000)
    include_descendants: bool = False


class ResolveConversationInput(StrictToolInput):
    workspace_id: str = Field(min_length=1)
    provider: ProviderType
    external_conversation_id: str | None = Field(default=None, max_length=256)
    external_project_ref: str | None = Field(default=None, max_length=256)
    project_id: str | None = None
    branch_id: str | None = None


class RetrieveContextInput(StrictToolInput):
    workspace_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    query: str = Field(min_length=1, max_length=10000)
    branch_id: str | None = None
    conversation_id: str | None = None
    max_tokens: int = Field(default=3000, ge=200, le=32000)
    top_k: int = Field(default=12, ge=1, le=50)
    include_cross_branch_dependencies: bool = True
    include_other_branches: bool = False
    include_descendants: bool = False
    agentic: bool = False
    compare_project_ids: list[str] = Field(default_factory=list, max_length=3)
    graph_routing: bool = False
    handoff_memory_id: str | None = Field(default=None, min_length=1, max_length=100)

    @model_validator(mode="after")
    def validate_comparison(self) -> RetrieveContextInput:
        project_ids = [self.project_id, *self.compare_project_ids]
        if any(not value.strip() for value in project_ids) or len(project_ids) != len(set(project_ids)):
            raise ValueError("Project IDs must be non-empty and unique.")
        if self.max_tokens < 200 * len(project_ids):
            raise ValueError("Comparison requires at least 200 context tokens per project.")
        if self.handoff_memory_id and not self.graph_routing:
            raise ValueError("A handoff memory requires graph_routing.")
        if self.graph_routing and (
            not self.branch_id
            or self.compare_project_ids
            or self.include_other_branches
            or self.max_tokens < 800
        ):
            raise ValueError("Graph routing requires a branch, one project, and at least 800 context tokens.")
        return self


class SearchMemoriesInput(StrictToolInput):
    workspace_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    query: str = Field(min_length=1, max_length=5000)
    branch_id: str | None = None
    include_descendants: bool = False
    top_k: int = Field(default=10, ge=1, le=50)
    categories: list[MemoryCategory] | None = None
    source_providers: list[ProviderType] | None = None


class GetMemoryInput(StrictToolInput):
    workspace_id: str = Field(min_length=1)
    memory_id: str = Field(min_length=1)


class GetMemoryHistoryInput(StrictToolInput):
    workspace_id: str = Field(min_length=1)
    memory_id: str = Field(min_length=1)


class RecordInteractionInput(StrictToolInput):
    workspace_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    branch_id: str = Field(min_length=1)
    conversation_id: str | None = None
    provider: ProviderType
    role: Literal["user", "assistant"] = "user"
    content: str = Field(min_length=1, max_length=50000)
    idempotency_key: str = Field(min_length=8, max_length=256)
    sequence_num: int = Field(default=0, ge=0)
    revision: int = Field(default=1, ge=1)
    external_message_id: str | None = None


class ProposeMemoryInput(StrictToolInput):
    workspace_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    branch_id: str | None = None
    conversation_id: str | None = None
    provider: ProviderType
    category: MemoryCategory = MemoryCategory.BRANCH
    scope: MemoryScope = MemoryScope.BRANCH
    title: str = Field(min_length=1, max_length=240)
    content: str = Field(min_length=1, max_length=20000)
    tags: list[str] = Field(default_factory=list, max_length=32)
    confidence: float | None = Field(default=0.8, ge=0.0, le=1.0)


class ProposeDecisionUpdateInput(StrictToolInput):
    workspace_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    branch_id: str | None = None
    provider: ProviderType
    decision_key: str = Field(min_length=2, max_length=120)
    title: str = Field(min_length=1, max_length=240)
    statement: str = Field(min_length=1, max_length=20000)
    rationale: str = Field(default="", max_length=5000)


class ReportConflictInput(StrictToolInput):
    workspace_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    branch_id: str | None = None
    existing_entity_type: Literal["memory", "project_decision"]
    existing_entity_id: str = Field(min_length=1)
    candidate_memory_id: str = Field(min_length=1)
    reason: str = Field(min_length=3, max_length=2000)
    severity: Literal["low", "medium", "high"] = "medium"


class CreateHandoffInput(StrictToolInput):
    workspace_id: str = Field(min_length=1)
    project_id: str = Field(min_length=1)
    source_branch_id: str = Field(min_length=1)
    target_branch_id: str = Field(min_length=1)
    source_provider: ProviderType
    target_provider: ProviderType
    summary: str = Field(min_length=1, max_length=20000)
    open_questions: list[str] = Field(default_factory=list, max_length=20)


class SaveWorkflowHandoffInput(SaveHandoffInput):
    workspace_id: HandoffId
    project_id: HandoffId
    branch_id: HandoffId


class ResumeWorkflowHandoffInput(ResumeHandoffInput):
    workspace_id: HandoffId
    project_id: HandoffId
    branch_id: HandoffId


class GetSyncStatusInput(StrictToolInput):
    workspace_id: str = Field(min_length=1)
    project_id: str | None = None


class AnswerFromMemoryInput(StrictMemoryInput):
    workspace_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,100}$")
    project_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,100}$")
    branch_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,100}$")


class MCPGatewayProtocol(Protocol):
    """Domain gateway invoked by MCP tools after caller authentication."""

    async def list_workspaces(self, caller: MCPCallerContext) -> dict[str, Any]: ...
    async def list_projects(self, caller: MCPCallerContext, params: ListProjectsInput) -> dict[str, Any]: ...
    async def list_branches(self, caller: MCPCallerContext, params: ListBranchesInput) -> dict[str, Any]: ...
    async def get_project_context(
        self, caller: MCPCallerContext, params: GetProjectContextInput
    ) -> dict[str, Any]: ...
    async def get_branch_context(
        self, caller: MCPCallerContext, params: GetBranchContextInput
    ) -> dict[str, Any]: ...
    async def resolve_conversation(
        self, caller: MCPCallerContext, params: ResolveConversationInput
    ) -> dict[str, Any]: ...
    async def retrieve_context(
        self, caller: MCPCallerContext, params: RetrieveContextInput
    ) -> dict[str, Any]: ...
    async def answer_from_memory(
        self, caller: MCPCallerContext, params: AnswerFromMemoryInput
    ) -> dict[str, Any]: ...
    async def search_memories(
        self, caller: MCPCallerContext, params: SearchMemoriesInput
    ) -> dict[str, Any]: ...
    async def get_memory(self, caller: MCPCallerContext, params: GetMemoryInput) -> dict[str, Any]: ...
    async def get_memory_history(
        self, caller: MCPCallerContext, params: GetMemoryHistoryInput
    ) -> dict[str, Any]: ...
    async def record_interaction(
        self, caller: MCPCallerContext, params: RecordInteractionInput
    ) -> dict[str, Any]: ...
    async def propose_memory(
        self, caller: MCPCallerContext, params: ProposeMemoryInput
    ) -> dict[str, Any]: ...
    async def propose_decision_update(
        self, caller: MCPCallerContext, params: ProposeDecisionUpdateInput
    ) -> dict[str, Any]: ...
    async def report_conflict(
        self, caller: MCPCallerContext, params: ReportConflictInput
    ) -> dict[str, Any]: ...
    async def create_handoff(
        self, caller: MCPCallerContext, params: CreateHandoffInput
    ) -> dict[str, Any]: ...

    async def save_workflow_handoff(
        self, caller: MCPCallerContext, params: SaveWorkflowHandoffInput
    ) -> dict[str, Any]: ...

    async def resume_workflow_handoff(
        self, caller: MCPCallerContext, params: ResumeWorkflowHandoffInput
    ) -> dict[str, Any]: ...
    async def get_sync_status(
        self, caller: MCPCallerContext, params: GetSyncStatusInput
    ) -> dict[str, Any]: ...
