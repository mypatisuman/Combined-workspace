"""Liveness, readiness, and public system info endpoints."""

from __future__ import annotations

from datetime import UTC, datetime

from combined_ws_contracts import (
    DependencyStatus,
    HealthResponse,
    ReadinessResponse,
    SystemInfoResponse,
)
from fastapi import APIRouter, Request, Response, status

router = APIRouter(tags=["system"])


@router.get("/healthz", response_model=HealthResponse)
async def liveness(request: Request) -> HealthResponse:
    settings = request.app.state.settings
    return HealthResponse(
        status="ok",
        service=settings.app_name,
        environment=settings.app_env,
        version=settings.app_version,
        timestamp=datetime.now(UTC),
    )


@router.get("/readyz", response_model=ReadinessResponse)
async def readiness(request: Request, response: Response) -> ReadinessResponse:
    settings = request.app.state.settings
    mongo_check = await request.app.state.mongo.check_readiness()
    redis_check = await request.app.state.redis.check_readiness()
    s3_check = await request.app.state.s3.check_readiness()

    checks = [mongo_check, redis_check, s3_check]
    all_healthy = all(c.status == DependencyStatus.HEALTHY for c in checks)
    if not all_healthy:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return ReadinessResponse(
        status="ready" if all_healthy else "degraded",
        service=settings.app_name,
        database_engine="mongodb",
        checks=checks,
        timestamp=datetime.now(UTC),
    )


@router.get("/api/v1/system/info", response_model=SystemInfoResponse)
async def system_info(request: Request) -> SystemInfoResponse:
    settings = request.app.state.settings
    return SystemInfoResponse(
        service=settings.app_name,
        version=settings.app_version,
        architecture_mode="modular_monolith",
        primary_database="mongodb",
        mcp_endpoint="/mcp",
        contracts_version="0.1.0",
    )
