"""Authorized project artifact uploads and memory provenance."""

from __future__ import annotations

import hashlib
import json
import mimetypes
from typing import Annotated, Any

from combined_ws_contracts.enums import (
    IngestionOrigin,
    MemoryCategory,
    MemoryScope,
    ProviderType,
)
from combined_ws_contracts.models import ArtifactDoc, MemoryDoc, MemorySourceDoc
from combined_ws_db.repositories.domain import MemoryRepository
from combined_ws_db.tenant_guard import TenantScope
from combined_ws_db.transactions import mongo_transaction
from combined_ws_mcp.access import ResourceId
from combined_ws_mcp.access import authorize_project_artifacts as authorize
from combined_ws_rag.knowledge_chunks import KnowledgeChunk, KnowledgeChunks
from fastapi import APIRouter, Header, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from pymongo.errors import DuplicateKeyError

router = APIRouter(tags=["artifacts"])
MAX_BYTES = 20 * 1024 * 1024


@router.get("/api/v1/workspaces/{workspace}/projects/{project}/artifacts")
async def list_artifacts(
    request: Request,
    workspace: ResourceId,
    project: ResourceId,
) -> list[dict[str, Any]]:
    db, scope = await authorize(request, workspace, project, False)
    cursor = (
        db["artifacts"]
        .find(
            scope.scoped_filter({"project_id": project, "branch_id": None, "status": "active"}),
            {"_id": 1, "filename": 1, "content_type": 1, "byte_size": 1},
        )
        .sort("_id", -1)
        .limit(100)
    )
    entries: list[dict[str, Any]] = await cursor.to_list(length=100)
    return entries


@router.get("/api/v1/workspaces/{workspace}/projects/{project}/artifacts/{artifact_id}")
async def download_artifact(
    request: Request,
    workspace: ResourceId,
    project: ResourceId,
    artifact_id: ResourceId,
) -> Response:
    db, scope = await authorize(request, workspace, project, False)
    entry = await db["artifacts"].find_one(
        scope.scoped_filter(
            {"_id": artifact_id, "project_id": project, "branch_id": None, "status": "active"}
        )
    )
    if not entry:
        raise HTTPException(404, "Project file not found.")
    data = await request.app.state.s3.get(entry["s3_key"], MAX_BYTES)
    return Response(
        data,
        media_type="application/octet-stream",
        headers={"Content-Disposition": "attachment", "X-Content-Type-Options": "nosniff"},
    )


class ArtifactChunkInput(BaseModel):
    offset: int = Field(default=0, ge=0)


_ARTIFACT_CHUNKS = (
    "/api/v1/workspaces/{workspace}/projects/{project}/artifacts/{artifact_id}/knowledge-chunks"
)


async def _graph_artifact(db: Any, scope: TenantScope, project: str, artifact_id: str) -> dict:
    document: dict | None = await db["artifacts"].find_one(
        scope.scoped_filter(
            {
                "_id": artifact_id,
                "project_id": project,
                "branch_id": None,
                "status": "active",
            }
        )
    )
    if not document:
        raise HTTPException(404, "Project file not found.")
    return document


@router.post(_ARTIFACT_CHUNKS)
async def derive_artifact_chunk(
    request: Request,
    workspace: ResourceId,
    project: ResourceId,
    artifact_id: ResourceId,
    body: ArtifactChunkInput,
) -> KnowledgeChunk:
    db, scope = await authorize(request, workspace, project, True)
    document = await _graph_artifact(db, scope, project, artifact_id)
    mime = document["content_type"]
    if not mime.startswith("text/") and mime not in {"application/json", "application/xml"}:
        raise HTTPException(415, "Knowledge extraction currently requires a UTF-8 text file.")
    try:
        data = await request.app.state.s3.get(document["s3_key"], MAX_BYTES)
        text = data.decode("utf-8")
    except ValueError as exc:
        raise HTTPException(422, "The file could not be processed as bounded UTF-8 text.") from exc
    if hashlib.sha256(data).hexdigest() != document["sha256"]:
        raise HTTPException(409, "The file changed since it was uploaded.")
    if body.offset > len(text):
        raise HTTPException(422, "The requested chunk is past the end of the file.")
    return await KnowledgeChunks(db).build_document(scope, project, document, text, body.offset)


@router.get(_ARTIFACT_CHUNKS)
async def get_artifact_chunks(
    request: Request,
    workspace: ResourceId,
    project: ResourceId,
    artifact_id: ResourceId,
    limit: Annotated[int, Query(ge=1, le=30)] = 8,
) -> list[KnowledgeChunk]:
    db, scope = await authorize(request, workspace, project, False)
    document = await _graph_artifact(db, scope, project, artifact_id)
    return await KnowledgeChunks(db).document_windows(scope, project, document, limit)


@router.post("/api/v1/workspaces/{workspace}/projects/{project}/artifacts", status_code=201)
async def upload_artifact(
    request: Request,
    workspace: ResourceId,
    project: ResourceId,
    filename: Annotated[str, Query(min_length=1, max_length=200)],
    length: Annotated[int | None, Header(alias="Content-Length")] = None,
    idempotency_key: Annotated[
        str | None, Header(alias="Idempotency-Key", pattern=r"^[A-Za-z0-9_.:-]{8,128}$")
    ] = None,
) -> dict[str, Any]:
    db, scope = await authorize(request, workspace, project, True)
    if filename in {".", ".."} or any(char in "/\\" or ord(char) < 32 for char in filename):
        raise HTTPException(422, "Invalid file name.")
    if length is not None and length > MAX_BYTES:
        raise HTTPException(413, "Files must be 20 MiB or smaller.")
    content = bytearray()
    async for chunk in request.stream():
        if len(content) + len(chunk) > MAX_BYTES:
            raise HTTPException(413, "Files must be 20 MiB or smaller.")
        content.extend(chunk)

    digest = hashlib.sha256(content).hexdigest()
    content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    stable_id = None
    if idempotency_key:
        fingerprint = json.dumps([workspace, project, scope.actor_user_id, idempotency_key])
        stable_id = f"art_{hashlib.sha256(fingerprint.encode()).hexdigest()}"

    def response(record: ArtifactDoc) -> dict[str, Any]:
        return {
            "_id": record.id,
            "filename": record.filename,
            "content_type": record.content_type,
            "byte_size": record.byte_size,
            "memory_id": record.memory_id,
        }

    async def replay() -> ArtifactDoc | None:
        if stable_id is None:
            return None
        prior = await db["artifacts"].find_one(
            scope.scoped_filter(
                {
                    "_id": stable_id,
                    "project_id": project,
                    "uploaded_by_user_id": scope.actor_user_id,
                }
            )
        )
        if not prior:
            return None
        existing = ArtifactDoc.model_validate(prior)
        if existing.status != "active" or existing.sha256 != digest or existing.filename != filename:
            raise HTTPException(409, "Idempotency-Key already belongs to a different upload.")
        return existing

    prior = await replay()
    if prior:
        return response(prior)
    artifact = ArtifactDoc(
        workspace_id=workspace,
        project_id=project,
        filename=filename,
        content_type=content_type,
        byte_size=len(content),
        sha256=digest,
        s3_key="",
        uploaded_by_user_id=scope.actor_user_id,
    )
    if stable_id:
        artifact.id = stable_id
    artifact.s3_key = f"{workspace}/{project}/{artifact.id}" + (f"/{digest}" if stable_id else "")
    description = f"Project file: {filename}\nArtifact ID: {artifact.id}\nType: {content_type}"
    if content_type.startswith("text/") or content_type in {"application/json", "application/xml"}:
        preview = bytes(content[:12000]).decode("utf-8", errors="replace").replace("\0", "")
        description += f"\n\nText preview:\n{preview}"
    memory = MemoryDoc(
        workspace_id=workspace,
        project_id=project,
        category=MemoryCategory.ARTIFACT,
        scope=MemoryScope.PROJECT,
        title=filename,
        content=description,
        content_hash=hashlib.sha256(description.encode()).hexdigest(),
        source_provider=ProviderType.OTHER,
    )
    source = MemorySourceDoc(
        workspace_id=workspace,
        project_id=project,
        memory_id=memory.id,
        memory_version=1,
        provider=ProviderType.OTHER,
        origin=IngestionOrigin.MANUAL_SUBMISSION,
        excerpt=f"Uploaded artifact {artifact.id}",
    )
    artifact.memory_id = memory.id
    await request.app.state.s3.put(artifact.s3_key, bytes(content))
    try:
        async with mongo_transaction(request.app.state.artifact_client) as session:
            await db["artifacts"].insert_one(artifact.model_dump(by_alias=True), session=session)
            await MemoryRepository(db).create_memory_with_version_and_source(
                scope,
                memory,
                source,
                change_reason="Uploaded project file",
                session=session,
            )
    except DuplicateKeyError:
        prior = await replay()
        if prior:
            return response(prior)
        raise
    return response(artifact)
