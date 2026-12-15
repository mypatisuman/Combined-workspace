"""Application-level tenant scope enforcement and NoSQL injection guards."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from combined_ws_contracts.enums import WorkspaceRole

from combined_ws_db.errors import TenantIsolationError, UnsafeQueryError


def reject_mongo_operators(payload: dict[str, Any]) -> dict[str, Any]:
    """Recursively reject user-supplied keys starting with `$` to prevent NoSQL injection."""
    for key, value in payload.items():
        if key.startswith("$"):
            raise UnsafeQueryError(f"Disallowed MongoDB operator key in input: {key}")
        if isinstance(value, dict):
            reject_mongo_operators(value)
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    reject_mongo_operators(item)
    return payload


@dataclass(frozen=True)
class TenantScope:
    """Authoritative server-derived tenant & permission boundary."""

    actor_user_id: str
    workspace_id: str
    role: WorkspaceRole
    allowed_project_ids: frozenset[str] | None = None
    allowed_branch_ids: frozenset[str] | None = None

    def assert_write_role(self) -> None:
        if self.role == WorkspaceRole.VIEWER:
            raise TenantIsolationError("Viewer role cannot perform mutating persistence operations.")

    def assert_admin_role(self) -> None:
        if self.role not in {WorkspaceRole.OWNER, WorkspaceRole.ADMIN}:
            raise TenantIsolationError("Owner or Admin role required for governance operation.")

    def assert_project_allowed(self, project_id: str) -> None:
        if self.allowed_project_ids is not None and project_id not in self.allowed_project_ids:
            raise TenantIsolationError(
                f"Actor '{self.actor_user_id}' is not authorized for project '{project_id}'."
            )

    def assert_branch_allowed(self, branch_id: str) -> None:
        if self.allowed_branch_ids is not None and branch_id not in self.allowed_branch_ids:
            raise TenantIsolationError(
                f"Actor '{self.actor_user_id}' is not authorized for branch '{branch_id}'."
            )

    def assert_document_tenant(self, doc: dict[str, Any]) -> None:
        doc_ws = doc.get("workspace_id")
        if doc_ws != self.workspace_id:
            raise TenantIsolationError(
                f"Cross-tenant reference rejected: expected '{self.workspace_id}', got '{doc_ws}'."
            )
        project_id = doc.get("project_id")
        if isinstance(project_id, str):
            self.assert_project_allowed(project_id)

    def scoped_filter(self, extra: dict[str, Any] | None = None) -> dict[str, Any]:
        """Build a tenant-isolated MongoDB filter with operator-injection protection."""
        base: dict[str, Any] = {"workspace_id": self.workspace_id}
        if extra:
            reject_mongo_operators(extra)
            if "workspace_id" in extra and extra["workspace_id"] != self.workspace_id:
                raise TenantIsolationError("Cannot override workspace_id in scoped query.")
            base.update(extra)
        if self.allowed_project_ids is not None and "project_id" not in base:
            base["project_id"] = {"$in": sorted(self.allowed_project_ids)}
        return base
