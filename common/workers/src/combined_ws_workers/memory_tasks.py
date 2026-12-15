"""Periodic Celery dispatch for MongoDB-backed extraction jobs."""

from __future__ import annotations

import asyncio

from combined_ws_core.circuit_breaker import CircuitBreaker
from combined_ws_core.config import get_settings
from combined_ws_db.mongodb import MongoClientManager
from combined_ws_memory.consolidation import MemoryConsolidationEngine
from combined_ws_memory.openai_extraction import OpenAIMemoryExtractor
from combined_ws_memory.sync_runner import ExtractionJobProcessor
from combined_ws_rag.rag_engine.embeddings import OpenAIQueryEmbedder

from combined_ws_workers.celery_app import celery_app


@celery_app.task(name="combined_ws_workers.memory_tasks.dispatch_due_extraction", ignore_result=True)
def dispatch_due_extraction() -> int:
    """MongoDB retains job intent independently of Celery delivery and worker restarts."""
    settings = get_settings()
    model, embedding_version, key = (
        settings.memory_extraction_model,
        settings.rag_openai_embedding_version,
        settings.openai_api_key,
    )
    if not settings.memory_extraction_enabled or not model or not embedding_version or not key:
        return 0
    api_key = key.get_secret_value()

    async def run() -> int:
        mongo = MongoClientManager(
            settings.mongodb_uri.get_secret_value(),
            settings.mongodb_db_name,
            settings.mongodb_connect_timeout_ms,
            require_replica_set=True,
        )
        try:
            db = mongo.database
            engine = MemoryConsolidationEngine(
                db,
                extractor=OpenAIMemoryExtractor(
                    api_key,
                    model,
                    CircuitBreaker(settings.circuit_failure_threshold, settings.circuit_cooldown_seconds),
                ),
                embedding_provider=OpenAIQueryEmbedder(
                    api_key,
                    embedding_version,
                    CircuitBreaker(settings.circuit_failure_threshold, settings.circuit_cooldown_seconds),
                ),
                require_embeddings=True,
            )
            processor = ExtractionJobProcessor(db, engine, transactional_client=db.client)
            return await processor.run_due(4)
        finally:
            await mongo.close()

    return asyncio.run(run())
