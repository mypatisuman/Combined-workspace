"""FastAPI modular monolith entrypoint for Combined WS."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, cast

from combined_ws_core.circuit_breaker import CircuitBreaker, CircuitOpenError
from combined_ws_core.config import Settings, get_settings
from combined_ws_core.logging import RequestContextMiddleware, configure_logging
from combined_ws_db.mongodb import MongoClientManager
from combined_ws_db.redis_client import RedisClientManager
from combined_ws_desktop.router import router as desktop_router
from combined_ws_mcp import build_mcp_asgi_app
from combined_ws_mcp.auth import MongoOAuth2Service, OAuth2Service
from combined_ws_mcp.gateway import MCPGatewayService
from combined_ws_mcp.gateway.auth_middleware import McpAuthMiddleware
from combined_ws_mcp.gateway.rate_limit import MCPRateLimiter, RateLimitBackend
from combined_ws_mcp.oauth_router import router as oauth_router
from combined_ws_plugin.router import router as plugin_router
from combined_ws_rag.agent_planner import OpenAIAgentModel
from combined_ws_rag.agent_runs import AgentRunService
from combined_ws_rag.grounded_answers import GroundedAnswerService
from combined_ws_rag.knowledge_graph_review import OpenAIClaimExtractor
from combined_ws_rag.rag_engine import HierarchicalHybridRAGEngine
from combined_ws_rag.rag_engine.cache import CacheBackend, RetrievalCache
from combined_ws_rag.rag_engine.embeddings import OpenAIQueryEmbedder
from combined_ws_rag.rag_engine.retrievers import MongoHybridRetriever
from combined_ws_rag.strict_memory import StrictMemoryService
from combined_ws_storage.s3 import S3ArtifactStore
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.requests import Request

from combined_ws_api.routers.agents import router as agents_router
from combined_ws_api.routers.artifacts import router as artifacts_router
from combined_ws_api.routers.health import router as health_router


def create_app(
    *,
    settings: Settings | None = None,
    mongo_manager: MongoClientManager | None = None,
    redis_manager: RedisClientManager | None = None,
    s3_store: S3ArtifactStore | None = None,
    db_override: Any | None = None,
    oauth_service: OAuth2Service | MongoOAuth2Service | None = None,
    mcp_gateway: MCPGatewayService | None = None,
) -> FastAPI:
    """Construct the FastAPI modular monolith application with mounted MCP endpoint."""
    cfg = settings or get_settings()
    configure_logging(cfg.log_level)
    embedding_breaker = CircuitBreaker(cfg.circuit_failure_threshold, cfg.circuit_cooldown_seconds)
    generation_breaker = CircuitBreaker(cfg.circuit_failure_threshold, cfg.circuit_cooldown_seconds)
    storage_breaker = CircuitBreaker(cfg.circuit_failure_threshold, cfg.circuit_cooldown_seconds)

    mongo = mongo_manager or MongoClientManager(
        uri=cfg.mongodb_uri.get_secret_value(),
        db_name=cfg.mongodb_db_name,
        connect_timeout_ms=cfg.mongodb_connect_timeout_ms,
        require_replica_set=cfg.mongodb_require_replica_set,
        replica_keyword_reads=cfg.mongodb_replica_keyword_reads,
        replica_max_staleness_seconds=cfg.mongodb_replica_max_staleness_seconds,
    )
    redis = redis_manager or RedisClientManager(url=cfg.redis_url.get_secret_value())
    rate_backend = cast(RateLimitBackend, redis.connect()) if cfg.distributed_rate_limit_enabled else None

    def limiter(name: str, requests: int) -> MCPRateLimiter:
        return MCPRateLimiter(
            max_requests=requests, backend=rate_backend, namespace=f"{cfg.rate_limit_namespace}:{name}",
        )
    s3 = s3_store or S3ArtifactStore(
        endpoint_url=cfg.s3_endpoint_url,
        region=cfg.s3_region,
        bucket=cfg.s3_bucket_artifacts,
        access_key_id=cfg.s3_access_key_id.get_secret_value(),
        secret_access_key=cfg.s3_secret_access_key.get_secret_value(),
        breaker=storage_breaker,
    )

    db = db_override if db_override is not None else getattr(mongo, "database", None)
    if oauth_service is not None:
        oauth = oauth_service
    elif cfg.app_env in {"staging", "production"}:
        if db is None:
            raise RuntimeError("Durable OAuth requires MongoDB in staging and production.")
        oauth = MongoOAuth2Service(
            db, issuer_url=cfg.oauth_issuer_url, signing_secret=cfg.app_secret_key.get_secret_value(),
        )
    else:
        oauth = OAuth2Service(
            issuer_url=cfg.oauth_issuer_url, signing_secret=cfg.app_secret_key.get_secret_value(),
        )
    gateway = mcp_gateway
    if db is not None:
        embedder = None
        if cfg.rag_openai_embedding_version is not None:
            if not cfg.openai_api_key or not cfg.openai_api_key.get_secret_value():
                raise ValueError("OPENAI_API_KEY is required when setting RAG_OPENAI_EMBEDDING_VERSION.")
            embedder = OpenAIQueryEmbedder(
                cfg.openai_api_key.get_secret_value(),
                cfg.rag_openai_embedding_version,
                embedding_breaker,
            )
        cache = None
        if cfg.rag_cache_enabled:
            namespace = cfg.rag_cache_namespace or cfg.mongodb_db_name
            cache = RetrievalCache(
                cast(CacheBackend, redis.connect()),
                cfg.app_secret_key.get_secret_value(),
                f"{namespace}:search={cfg.rag_mongodb_search_enabled}",
                cfg.rag_cache_embedding_ttl,
                cfg.rag_cache_candidate_ttl,
            )
        rag = HierarchicalHybridRAGEngine(
            db,
            embedding_provider=embedder,
            retriever=MongoHybridRetriever(
                db,
                supports_atlas_search=cfg.rag_mongodb_search_enabled,
                keyword_db=mongo.keyword_database if db_override is None else None,
            ),
            cache=cache,
        )
        if gateway is None:
            gateway = MCPGatewayService(
                db, rag_engine=rag, rate_limiter=limiter("mcp", 120),
                ingestion_client=db.client if cfg.memory_extraction_enabled and db_override is None else None,
            )
        planner = None
        answerer = None
        if cfg.agent_openai_planner_model:
            if not cfg.openai_api_key or not cfg.openai_api_key.get_secret_value():
                raise ValueError("OPENAI_API_KEY is required when setting AGENT_OPENAI_PLANNER_MODEL.")
            planner = OpenAIAgentModel(
                cfg.openai_api_key.get_secret_value(),
                cfg.agent_openai_planner_model,
                generation_breaker,
            )
        if cfg.agent_openai_answer_model:
            if not cfg.openai_api_key or not cfg.openai_api_key.get_secret_value():
                raise ValueError("OPENAI_API_KEY is required when setting AGENT_OPENAI_ANSWER_MODEL.")
            answerer = GroundedAnswerService(
                db,
                OpenAIAgentModel(
                    cfg.openai_api_key.get_secret_value(), cfg.agent_openai_answer_model, generation_breaker
                ),
                cfg.agent_answer_context_window,
            )
    mcp_asgi = build_mcp_asgi_app(
        gateway=gateway,
        allowed_hosts=cfg.mcp_allowed_host_list,
        allowed_origins=cfg.mcp_extension_origin_list,
        streamable_http_path="/mcp",
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with mcp_asgi.router.lifespan_context(app):
            yield
        await mongo.close()
        await redis.close()

    application = FastAPI(
        title="Combined WS API",
        version=cfg.app_version,
        description="Vendor-independent cross-platform AI project intelligence backend",
        lifespan=lifespan,
    )

    application.state.settings = cfg
    application.state.mongo = mongo
    application.state.redis = redis
    application.state.s3 = s3
    application.state.oauth = oauth
    application.state.connector_login_limit = limiter("connector-login", 10)
    application.state.mcp_gateway = gateway
    application.state.artifact_db = db
    application.state.artifact_client = db.client if db_override is None and db is not None else None
    if db is not None:
        application.state.agent_db = db
        application.state.agent_runs = AgentRunService(db, rag, planner, answerer)
        application.state.strict_memory = StrictMemoryService(db, rag)
        application.state.workflow_planner = planner
        application.state.agent_rate_limiter = limiter("agents", 15)
        application.state.claim_extractor = None
        if cfg.knowledge_graph_extraction_model:
            key = cfg.openai_api_key.get_secret_value() if cfg.openai_api_key else ""
            if not key:
                raise ValueError("OPENAI_API_KEY is required when setting KNOWLEDGE_GRAPH_EXTRACTION_MODEL.")
            application.state.claim_extractor = OpenAIClaimExtractor(
                OpenAIAgentModel(key, cfg.knowledge_graph_extraction_model, generation_breaker)
            )

    application.add_middleware(McpAuthMiddleware, oauth_service=oauth)
    application.add_middleware(RequestContextMiddleware)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=[*cfg.cors_origin_list, *cfg.mcp_extension_origin_list],
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["*"],
    )

    application.include_router(health_router)

    @application.exception_handler(CircuitOpenError)
    async def dependency_circuit_open(_request: Request, error: CircuitOpenError) -> JSONResponse:
        return JSONResponse(
            {"detail": str(error)},
            status_code=503,
            headers={"Retry-After": str(error.retry_after)},
        )

    application.include_router(oauth_router)
    application.include_router(artifacts_router)
    application.include_router(plugin_router)
    if db is not None:
        application.include_router(agents_router)
        application.include_router(desktop_router)
    application.mount("/", mcp_asgi)

    return application


app = create_app()
