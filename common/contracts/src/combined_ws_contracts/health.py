"""Shared health, readiness, and system metadata contracts."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from combined_ws_contracts.enums import DependencyStatus


class DependencyCheck(BaseModel):
    name: str
    status: DependencyStatus
    latency_ms: float | None = None
    detail: str | None = None


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"
    service: str
    environment: str
    version: str
    timestamp: datetime


class ReadinessResponse(BaseModel):
    status: Literal["ready", "degraded"]
    service: str
    database_engine: Literal["mongodb"] = "mongodb"
    checks: list[DependencyCheck] = Field(default_factory=list)
    timestamp: datetime


class SystemInfoResponse(BaseModel):
    service: str
    version: str
    architecture_mode: Literal["modular_monolith"] = "modular_monolith"
    primary_database: Literal["mongodb"] = "mongodb"
    mcp_endpoint: str = "/mcp"
    contracts_version: str = "0.1.0"
