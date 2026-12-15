"""Contracts shared by the handoff clients and services."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from combined_ws_contracts.agents import StrictMemoryPassage
from combined_ws_contracts.enums import ProviderType

HandoffId = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,100}$")]
HandoffNote = Annotated[str, Field(min_length=1, max_length=300)]


class HandoffInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SaveHandoffInput(HandoffInput):
    request_id: HandoffId
    handoff_id: HandoffId | None = None
    expected_revision: int | None = Field(default=None, ge=1)
    destination_branch_id: HandoffId | None = None
    source_conversation_id: HandoffId | None = None
    destination_conversation_id: HandoffId | None = None
    source_provider: ProviderType
    target_provider: ProviderType
    title: str = Field(min_length=1, max_length=160)
    objective: str = Field(min_length=1, max_length=800)
    last_completed: str = Field(default="", max_length=800)
    next_action: str = Field(min_length=1, max_length=800)
    blockers: list[HandoffNote] = Field(default_factory=list, max_length=8)
    open_questions: list[HandoffNote] = Field(default_factory=list, max_length=8)

    @model_validator(mode="after")
    def require_revision_for_edit(self) -> "SaveHandoffInput":
        if (self.handoff_id is None) != (self.expected_revision is None):
            raise ValueError("Editing a handoff requires its ID and expected revision.")
        return self


class ReviewHandoffInput(HandoffInput):
    handoff_id: HandoffId
    revision: int = Field(ge=1)
    action: Literal["ready", "archive"]


class ResumeHandoffInput(HandoffInput):
    handoff_id: HandoffId | None = None
    conversation_id: HandoffId | None = None
    target_provider: ProviderType | None = None
    query: str = Field(default="", max_length=2000)


class HandoffChoice(BaseModel):
    handoff_id: str
    title: str
    revision: int
    source_branch_id: str
    destination_branch_id: str
    source_conversation_id: str | None = None
    destination_conversation_id: str | None = None
    state: Literal["draft", "ready", "archived"]
    source_provider: ProviderType
    target_provider: ProviderType


class HandoffResult(BaseModel):
    status: Literal[
        "draft", "ready", "archived", "needs_review", "needs_clarification",
        "insufficient_evidence", "conflict", "unavailable",
    ]
    detail: str
    handoff: HandoffChoice | None = None
    objective: str | None = None
    last_completed: str | None = None
    next_action: str | None = None
    blockers: list[str] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    passages: list[StrictMemoryPassage] = Field(default_factory=list)
    choices: list[HandoffChoice] = Field(default_factory=list)
