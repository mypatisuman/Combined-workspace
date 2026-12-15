"""Base tenant-isolated MongoDB repository with optimistic concurrency control."""

from __future__ import annotations

from typing import Any, TypeVar

from combined_ws_contracts.models import MongoDocumentModel, utc_now
from pymongo.asynchronous.database import AsyncDatabase

from combined_ws_db.errors import ConcurrencyConflictError, ReferentialIntegrityError
from combined_ws_db.tenant_guard import TenantScope, reject_mongo_operators

ModelT = TypeVar("ModelT", bound=MongoDocumentModel)


class BaseTenantRepository:
    """Enforces workspace scoping, strict validation, and optimistic concurrency."""

    def __init__(self, db: AsyncDatabase[dict[str, Any]]) -> None:
        self._db = db

    async def _insert(
        self,
        collection: str,
        scope: TenantScope,
        model: ModelT,
        *,
        session: Any | None = None,
    ) -> ModelT:
        scope.assert_write_role()
        payload = model.model_dump(by_alias=True)
        scope.assert_document_tenant(payload)
        await self._db[collection].insert_one(payload, session=session)
        return model

    async def _find_one_scoped(
        self,
        collection: str,
        scope: TenantScope,
        doc_id: str,
        *,
        extra_filter: dict[str, Any] | None = None,
        exclude_deleted: bool = False,
        session: Any | None = None,
    ) -> dict[str, Any] | None:
        query = scope.scoped_filter({"_id": doc_id, **(extra_filter or {})})
        if exclude_deleted:
            query["status"] = {"$ne": "deleted"}
        return await self._db[collection].find_one(query, session=session)

    async def _find_many_scoped(
        self,
        collection: str,
        scope: TenantScope,
        extra_filter: dict[str, Any] | None = None,
        *,
        exclude_deleted: bool = False,
        limit: int = 100,
        session: Any | None = None,
    ) -> list[dict[str, Any]]:
        query = scope.scoped_filter(extra_filter)
        if exclude_deleted:
            query["status"] = {"$ne": "deleted"}
        cursor = self._db[collection].find(query, session=session).limit(limit)
        return await cursor.to_list(length=limit)

    async def _update_with_version(
        self,
        collection: str,
        scope: TenantScope,
        doc_id: str,
        expected_version: int,
        updates: dict[str, Any],
        *,
        session: Any | None = None,
    ) -> dict[str, Any]:
        scope.assert_write_role()
        reject_mongo_operators(updates)
        if "workspace_id" in updates or "_id" in updates or "version" in updates:
            raise ValueError("Cannot directly mutate immutable identity or version fields.")

        query = scope.scoped_filter({"_id": doc_id, "version": expected_version})
        result = await self._db[collection].update_one(
            query,
            {
                "$set": {**updates, "updated_at": utc_now()},
                "$inc": {"version": 1},
            },
            session=session,
        )
        if result.matched_count == 0:
            existing = await self._find_one_scoped(collection, scope, doc_id, session=session)
            if existing is None:
                raise ReferentialIntegrityError(
                    f"Entity '{doc_id}' not found in workspace '{scope.workspace_id}'."
                )
            raise ConcurrencyConflictError(
                f"Optimistic concurrency conflict on {collection} '{doc_id}': "
                f"expected version {expected_version}, found {existing.get('version')}."
            )
        updated = await self._find_one_scoped(collection, scope, doc_id, session=session)
        assert updated is not None
        return updated
