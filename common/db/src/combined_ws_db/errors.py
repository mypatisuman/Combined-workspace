"""Persistence, isolation, integrity, and concurrency domain exceptions."""


class PersistenceError(Exception):
    """Base error for MongoDB repository and integrity operations."""


class TenantIsolationError(PersistenceError):
    """Raised on cross-tenant access or cross-tenant reference attempts."""


class ReferentialIntegrityError(PersistenceError):
    """Raised when a referenced parent/target entity is missing or creates a cycle."""


class ConcurrencyConflictError(PersistenceError):
    """Raised when an optimistic concurrency `version` check fails."""


class UnsafeQueryError(PersistenceError):
    """Raised when an untrusted filter contains disallowed MongoDB `$` operators."""
