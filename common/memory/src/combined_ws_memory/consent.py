"""Consent verification for authorized conversation capture and memory writes."""

from __future__ import annotations

from typing import Any

from combined_ws_contracts.enums import IngestionOrigin, ProviderType
from combined_ws_db.errors import TenantIsolationError
from combined_ws_db.tenant_guard import TenantScope
from pymongo.asynchronous.database import AsyncDatabase


class ConsentRequiredError(TenantIsolationError):
    """Raised when active user/workspace consent for the capture origin is missing or revoked."""


def resolve_required_capture_modes(origin: IngestionOrigin) -> tuple[str, ...]:
    """Map an ingestion origin to acceptable consent_records capture modes."""
    if origin == IngestionOrigin.NATIVE_OBSERVED:
        return ("manual_extension", "auto_extension", "mcp_write")
    if origin == IngestionOrigin.EXPLICIT_IMPORT:
        return ("archive_import",)
    if origin == IngestionOrigin.MANUAL_SUBMISSION:
        return ("mcp_write", "manual_extension")
    return ("mcp_write", "manual_extension", "auto_extension", "archive_import")


class ConsentGuard:
    """Verifies active consent_records before allowing ingestion into MongoDB."""

    def __init__(self, db: AsyncDatabase[dict[str, Any]]) -> None:
        self._db = db

    async def assert_consent(
        self,
        scope: TenantScope,
        *,
        provider: ProviderType,
        origin: IngestionOrigin,
        session: Any | None = None,
    ) -> None:
        if origin == IngestionOrigin.API_CONTROLLED:
            # Direct API workspace is explicitly initiated by the authenticated user inside Combined WS
            return

        modes = resolve_required_capture_modes(origin)
        query = {
            "workspace_id": scope.workspace_id,
            "user_id": scope.actor_user_id,
            "provider": provider.value,
            "granted": True,
            "revoked_at": None,
            "capture_mode": {"$in": list(modes)},
        }
        record = await self._db["consent_records"].find_one(query, session=session)
        if record is None:
            raise ConsentRequiredError(
                f"Active consent required for user '{scope.actor_user_id}' on provider "
                f"'{provider.value}' ({origin.value})."
            )
