"""Provider-independent ingestion validation, normalization, and idempotent persistence."""

from __future__ import annotations

import json
from typing import Any, Literal

from combined_ws_contracts.enums import IngestionOrigin, ProviderType
from combined_ws_contracts.ingestion import IngestionEventType, IngestionInput, IngestionResult
from combined_ws_contracts.models import (
    ConversationDoc,
    IngestionEventDoc,
    MessageDoc,
    SyncEventDoc,
    SyncJobDoc,
    new_id,
    utc_now,
)
from combined_ws_db.errors import ReferentialIntegrityError
from combined_ws_db.repositories import ConversationRepository
from combined_ws_db.tenant_guard import TenantScope, reject_mongo_operators
from combined_ws_db.transactions import mongo_transaction
from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import DuplicateKeyError

from combined_ws_memory.consent import ConsentGuard
from combined_ws_memory.normalizer import (
    compute_content_hash,
    normalize_content,
    redact_sensitive_content,
)


def _infer_message_role(
    event_type: IngestionEventType,
    explicit_role: Literal["user", "assistant", "system", "tool"] | None,
) -> Literal["user", "assistant", "system", "tool"] | None:
    if explicit_role is not None:
        return explicit_role
    mapping: dict[IngestionEventType, Literal["user", "assistant", "system", "tool"]] = {
        IngestionEventType.USER_PROMPT: "user",
        IngestionEventType.ASSISTANT_RESPONSE: "assistant",
        IngestionEventType.IMPORTED_CONVERSATION: "user",
    }
    return mapping.get(event_type)


class MemoryIngestionService:
    """Validates, redacts, checks consent, and persists idempotent ingestion events."""

    def __init__(
        self,
        db: AsyncDatabase[dict[str, Any]],
        *,
        transactional_client: AsyncMongoClient[dict[str, Any]] | None = None,
    ) -> None:
        self._db = db
        self._transactional_client = transactional_client
        self._convs = ConversationRepository(db)
        self._consent = ConsentGuard(db)

    async def ingest(
        self,
        scope: TenantScope,
        payload: IngestionInput,
        *,
        session: Any | None = None,
    ) -> IngestionResult:
        if session is not None or self._transactional_client is None:
            return await self._persist(scope, payload, session=session)

        try:
            async with mongo_transaction(self._transactional_client) as transaction:
                return await self._persist(scope, payload, session=transaction)
        except DuplicateKeyError:
            # A concurrent attempt may have committed first. The normal replay path
            # checks its scope and content. A different revision still fails safely.
            async with mongo_transaction(self._transactional_client) as transaction:
                return await self._persist(scope, payload, session=transaction)

    async def _persist(
        self,
        scope: TenantScope,
        payload: IngestionInput,
        *,
        session: Any | None,
    ) -> IngestionResult:
        scope.assert_write_role()
        if payload.workspace_id != scope.workspace_id:
            raise ReferentialIntegrityError("Payload workspace_id does not match authenticated TenantScope.")
        scope.assert_project_allowed(payload.project_id)
        if payload.branch_id is None and scope.allowed_branch_ids is not None:
            raise ReferentialIntegrityError("Branch access is required for this ingestion event.")
        if payload.branch_id is not None:
            scope.assert_branch_allowed(payload.branch_id)
        reject_mongo_operators(payload.metadata)

        # Verify project & branch exist inside caller's workspace
        project = await self._db["projects"].find_one(
            {"_id": payload.project_id, "workspace_id": scope.workspace_id, "status": "active"},
            session=session,
        )
        if project is None:
            raise ReferentialIntegrityError(
                f"Project '{payload.project_id}' not found in workspace '{scope.workspace_id}'."
            )
        if payload.branch_id is not None:
            branch = await self._db["branches"].find_one(
                {
                    **scope.scoped_filter({"_id": payload.branch_id, "project_id": payload.project_id}),
                    "status": "active",
                },
                session=session,
            )
            if branch is None:
                raise ReferentialIntegrityError(
                    f"Branch '{payload.branch_id}' not found in project '{payload.project_id}'."
                )

        # Check active consent
        await self._consent.assert_consent(
            scope,
            provider=payload.provider,
            origin=payload.origin,
            session=session,
        )

        normalized = normalize_content(payload.content)
        sanitized, redaction_count = redact_sensitive_content(normalized)
        payload_hash = compute_content_hash(sanitized)
        request_record = payload.model_dump(mode="json")
        request_record["content"] = sanitized
        request_hash = compute_content_hash(json.dumps(request_record, sort_keys=True))

        event_doc = IngestionEventDoc(
            workspace_id=scope.workspace_id,
            project_id=payload.project_id,
            branch_id=payload.branch_id,
            conversation_id=payload.conversation_id,
            provider=payload.provider,
            origin=payload.origin,
            actor_user_id=scope.actor_user_id,
            request_hash=request_hash,
            idempotency_key=payload.idempotency_key,
            external_event_id=payload.external_message_id,
            payload_hash=payload_hash,
            processing_status="accepted",
        )
        stored_event, created = await self._convs.record_ingestion_idempotent(
            scope, event_doc, session=session
        )
        if not created:
            if (
                any(
                    getattr(stored_event, field) != getattr(event_doc, field)
                    for field in ("project_id", "branch_id", "conversation_id", "origin", "payload_hash")
                )
                or (
                    stored_event.actor_user_id is not None
                    and stored_event.actor_user_id != scope.actor_user_id
                )
                or (stored_event.request_hash is not None and stored_event.request_hash != request_hash)
            ):
                raise ReferentialIntegrityError("The idempotency key is bound to another ingestion event.")
            existing_job = await self._db["sync_jobs"].find_one(
                scope.scoped_filter({"idempotency_key": f"extract:{stored_event.id}"}),
                session=session,
            )
            return IngestionResult(
                ingestion_event_id=stored_event.id,
                deduplicated=True,
                message_id=stored_event.message_id,
                sync_job_id=existing_job["_id"] if existing_job else None,
                redacted_secrets_count=0,
                processing_status=stored_event.processing_status,
            )

        # Persist raw message turn (including edits/revisions) if part of a conversation
        message_id: str | None = None
        role = _infer_message_role(payload.event_type, payload.role)
        if payload.conversation_id is not None and role is not None:
            if payload.branch_id is None:
                raise ReferentialIntegrityError(
                    "branch_id is required when persisting a conversation message."
                )
            existing_conv = await self._db["conversations"].find_one(
                scope.scoped_filter({"_id": payload.conversation_id, "project_id": payload.project_id}),
                session=session,
            )
            if existing_conv is not None:
                if existing_conv["branch_id"] != payload.branch_id or existing_conv["status"] != "active":
                    raise ReferentialIntegrityError("The conversation is unavailable on this branch.")
            else:
                await self._convs.create_conversation(
                    scope,
                    ConversationDoc(
                        _id=payload.conversation_id,
                        workspace_id=scope.workspace_id,
                        project_id=payload.project_id,
                        branch_id=payload.branch_id,
                        title=payload.title or f"{payload.provider.value} conversation",
                        origin=payload.origin,
                    ),
                    session=session,
                )

            msg = MessageDoc(
                workspace_id=scope.workspace_id,
                project_id=payload.project_id,
                branch_id=payload.branch_id,
                conversation_id=payload.conversation_id,
                sequence_num=payload.sequence_num,
                revision=payload.revision,
                role=role,
                provider=payload.provider,
                model_name=payload.model_name,
                origin=payload.origin,
                content=sanitized,
                content_hash=payload_hash,
                external_message_id=payload.external_message_id,
                captured_by_user_id=scope.actor_user_id,
            )
            saved_msg = await self._convs.append_message(scope, msg, session=session)
            message_id = saved_msg.id

        # Store normalized payload snapshot on ingestion_events metadata via SyncJob + payload store
        await self._db["ingestion_events"].update_one(
            scope.scoped_filter({"_id": stored_event.id}),
            {
                "$set": {
                    "normalized_content": sanitized,
                    "event_type": payload.event_type.value,
                    "title": payload.title,
                    "decision_key": payload.decision_key,
                    "tags": payload.tags,
                    "user_confirmed": payload.user_confirmed,
                    "message_id": message_id,
                    "redacted_secrets_count": redaction_count,
                    "updated_at": utc_now(),
                }
            },
            session=session,
        )

        sync_job = SyncJobDoc(
            _id=new_id("sjob"),
            workspace_id=scope.workspace_id,
            project_id=payload.project_id,
            branch_id=payload.branch_id,
            ingestion_event_id=stored_event.id,
            job_type="extraction",
            idempotency_key=f"extract:{stored_event.id}",
            status="queued",
            attempt_count=0,
            max_attempts=3,
        )
        await self._db["sync_jobs"].insert_one(sync_job.model_dump(by_alias=True), session=session)
        sync_evt = SyncEventDoc(
            workspace_id=scope.workspace_id,
            sync_job_id=sync_job.id,
            event_type="ingestion.accepted",
            status="ok",
            detail=f"Accepted {payload.event_type.value} from {payload.provider.value}",
        )
        await self._db["sync_events"].insert_one(sync_evt.model_dump(by_alias=True), session=session)

        return IngestionResult(
            ingestion_event_id=stored_event.id,
            deduplicated=False,
            message_id=message_id,
            sync_job_id=sync_job.id,
            redacted_secrets_count=redaction_count,
            processing_status="accepted",
        )


def resolve_origin_for_event_type(
    event_type: IngestionEventType, *, default_origin: IngestionOrigin = IngestionOrigin.MANUAL_SUBMISSION
) -> IngestionOrigin:
    """Helper for callers normalizing explicit imports vs manual entries."""
    if event_type == IngestionEventType.IMPORTED_CONVERSATION:
        return IngestionOrigin.EXPLICIT_IMPORT
    return default_origin


def provider_from_str(value: str) -> ProviderType:
    """Normalize provider string safely to ProviderType enum."""
    try:
        return ProviderType(value.lower())
    except ValueError:
        return ProviderType.OTHER
