"""Desktop-specific REST endpoints for target discovery and local project linking."""

from __future__ import annotations

import hashlib
from typing import Annotated, Any

from combined_ws_contracts.enums import WorkspaceRole
from combined_ws_contracts.models import ProjectDoc, WorkspaceDoc, WorkspaceMemberDoc
from combined_ws_db.transactions import mongo_transaction
from combined_ws_mcp.access import authenticate, authorize_project_artifacts
from combined_ws_mcp.gateway.rate_limit import RateLimitExceededError
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from pymongo.asynchronous.database import AsyncDatabase

router = APIRouter(tags=["desktop"])


class DesktopProjectLink(BaseModel):
    local_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,100}$")
    name: str = Field(min_length=1, max_length=160, pattern=r"\S")


class DesktopChatTarget(BaseModel):
    id: str
    name: str
    parent_id: str | None = None


@router.post("/api/v1/desktop/project-link")
async def link_desktop_project(request: Request, body: DesktopProjectLink) -> dict[str, str]:
    caller = await authenticate(request, True)
    user = caller.user_id
    owner_hash = hashlib.sha256(user.encode()).hexdigest()
    project_hash = hashlib.sha256(f"{owner_hash}:{body.local_id}".encode()).hexdigest()
    workspace = f"ws_desktop_{owner_hash}"
    project = f"proj_desktop_{project_hash}"
    db = request.app.state.artifact_db
    documents = (
        (
            "workspaces",
            WorkspaceDoc(
                _id=workspace,
                name="Desktop workspace",
                slug=workspace,
                owner_user_id=user,
            ),
        ),
        (
            "workspace_members",
            WorkspaceMemberDoc(
                _id=f"wm_desktop_{owner_hash}",
                workspace_id=workspace,
                user_id=user,
                role=WorkspaceRole.OWNER,
            ),
        ),
    )
    async with mongo_transaction(request.app.state.artifact_client) as session:
        for collection, document in documents:
            await db[collection].update_one(
                {"_id": document.id},
                {"$setOnInsert": document.model_dump(by_alias=True)},
                upsert=True,
                session=session,
            )
        owner = await db["workspaces"].find_one({"_id": workspace, "owner_user_id": user}, session=session)
        member = await db["workspace_members"].find_one(
            {"workspace_id": workspace, "user_id": user, "status": "active", "role": "owner"},
            session=session,
        )
        if (
            not owner
            or owner.get("is_archived")
            or not member
            or any(member.get(field) is not None for field in ("allowed_project_ids", "allowed_branch_ids"))
        ):
            raise HTTPException(403, "Desktop workspace access is required.")
        record = ProjectDoc(_id=project, workspace_id=workspace, name=body.name, slug=project)
        await db["projects"].update_one(
            {"_id": project, "workspace_id": workspace},
            {"$setOnInsert": record.model_dump(by_alias=True)},
            upsert=True,
            session=session,
        )
    await authorize_project_artifacts(request, workspace, project, True)
    return {"workspace": workspace, "project": project}


@router.get("/api/v1/desktop/chat-targets")
async def list_desktop_chat_targets(
    request: Request,
    workspace: Annotated[str | None, Query(pattern=r"^[a-zA-Z0-9_-]{1,100}$")] = None,
    project: Annotated[str | None, Query(pattern=r"^[a-zA-Z0-9_-]{1,100}$")] = None,
) -> list[DesktopChatTarget]:
    caller = await authenticate(request, True)
    db: AsyncDatabase[dict[str, Any]] = request.app.state.agent_db
    try:
        await request.app.state.agent_rate_limiter.acheck(f"desktop-targets:{caller.user_id}")
    except RateLimitExceededError as exc:
        raise HTTPException(429, "Too many shared memory requests. Try again shortly.") from exc
    membership: dict[str, Any] = {
        "user_id": caller.user_id,
        "status": "active",
        "role": {"$in": ["owner", "admin", "editor"]},
        "allowed_branch_ids": None,
    }
    if workspace is None:
        if project is not None:
            raise HTTPException(422, "A workspace is required to list project branches.")
        members = await db["workspace_members"].find(membership, {"workspace_id": 1}).limit(200).to_list(200)
        rows = db["workspaces"].find(
            {"_id": {"$in": [member["workspace_id"] for member in members]}, "is_archived": {"$ne": True}},
            {"name": 1},
        )
    else:
        member = await db["workspace_members"].find_one({**membership, "workspace_id": workspace})
        if member is None:
            raise HTTPException(403, "Project-wide write access is required to create a chat instance.")
        if not await db["workspaces"].find_one({"_id": workspace, "is_archived": {"$ne": True}}, {"_id": 1}):
            raise HTTPException(404, "Active workspace not found.")
        allowed_projects = member.get("allowed_project_ids")
        projects: dict[str, Any] = {"workspace_id": workspace, "status": "active"}
        if project is None:
            if allowed_projects is not None:
                projects["_id"] = {"$in": allowed_projects}
            rows = db["projects"].find(projects, {"name": 1})
        else:
            if allowed_projects is not None and project not in allowed_projects:
                raise HTTPException(403, "Project access is required.")
            if not await db["projects"].find_one({**projects, "_id": project}, {"_id": 1}):
                raise HTTPException(404, "Active project not found.")
            rows = db["branches"].find(
                {"workspace_id": workspace, "project_id": project, "status": "active"},
                {"name": 1, "parent_branch_id": 1},
            )
    return [
        DesktopChatTarget(id=row["_id"], name=row["name"], parent_id=row.get("parent_branch_id"))
        for row in await rows.sort([("name", 1), ("_id", 1)]).limit(200).to_list(200)
    ]
