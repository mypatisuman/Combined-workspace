"""Celery background worker configuration and baseline smoke task."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import cast

from celery import Celery
from combined_ws_core.config import get_settings
from combined_ws_db.mongodb import MongoClientManager
from combined_ws_db.redis_client import RedisClientManager
from combined_ws_rag.knowledge_graph import KnowledgeGraphReconciler
from combined_ws_rag.swarm import SwarmService
from combined_ws_rag.workflow_events import Publisher, relay_events


def create_celery_app() -> Celery:
    settings = get_settings()
    app = Celery(
        "combined_ws_worker",
        broker=settings.celery_broker_url.get_secret_value(),
        backend=settings.celery_result_backend.get_secret_value(),
        include=["combined_ws_workers.memory_tasks"],
    )
    app.conf.update(
        task_serializer="json",
        accept_content=["json"],
        result_serializer="json",
        timezone="UTC",
        enable_utc=True,
        task_acks_late=True,
        worker_prefetch_multiplier=1,
        task_routes={
            "combined_ws_workers.celery_app.ping_task": {"queue": "ingestion"},
        },
    )
    schedule = {}
    if settings.memory_extraction_enabled:
        schedule["dispatch-due-extraction"] = {
            "task": "combined_ws_workers.memory_tasks.dispatch_due_extraction",
            "schedule": 15,
            "options": {"expires": 30},
        }
    if settings.knowledge_graph_sync_enabled:
        schedule["reconcile-knowledge-graph"] = {
            "task": "combined_ws_workers.celery_app.reconcile_knowledge_graph",
            "schedule": settings.knowledge_graph_sync_interval_seconds,
            "options": {"expires": settings.knowledge_graph_sync_interval_seconds},
        }
    if settings.agent_workflow_background_enabled:
        schedule["advance-agent-workflows"] = {
            "task": "combined_ws_workers.celery_app.advance_agent_workflows",
            "schedule": 30,
            "options": {"expires": 30},
        }
    if settings.workflow_pubsub_enabled:
        for member in settings.workflow_relay_members or (None,):
            options = {"expires": 10}
            name = "relay-workflow-notifications"
            schedule[name if member is None else f"{name}.{member}"] = {
                "task": "combined_ws_workers.celery_app.relay_workflow_notifications",
                "schedule": 2,
                "args": (member,),
                "options": {**options, "queue": f"workflow-events.{member}"} if member else options,
            }
    app.conf.beat_schedule = schedule
    return app


celery_app = create_celery_app()


@celery_app.task(name="combined_ws_workers.celery_app.ping_task")
def ping_task(echo: str = "ok") -> dict[str, str]:
    """Deterministic worker smoke task."""
    return {
        "status": "ok",
        "echo": echo,
        "timestamp": datetime.now(UTC).isoformat(),
    }


@celery_app.task(name="combined_ws_workers.celery_app.reconcile_knowledge_graph", ignore_result=True)
def reconcile_knowledge_graph() -> None:
    settings = get_settings()
    if not settings.knowledge_graph_sync_enabled:
        return

    async def run() -> None:
        mongo = MongoClientManager(
            settings.mongodb_uri.get_secret_value(),
            settings.mongodb_db_name,
            settings.mongodb_connect_timeout_ms,
            require_replica_set=settings.mongodb_require_replica_set,
        )
        try:
            reconciler = KnowledgeGraphReconciler(mongo.database)
            await reconciler.run_batch("memory")
            await reconciler.run_batch("decision")
        finally:
            await mongo.close()

    asyncio.run(run())


@celery_app.task(name="combined_ws_workers.celery_app.advance_agent_workflows", ignore_result=True)
def advance_agent_workflows() -> None:
    settings = get_settings()
    if not settings.agent_workflow_background_enabled:
        return

    async def run() -> None:
        mongo = MongoClientManager(
            settings.mongodb_uri.get_secret_value(),
            settings.mongodb_db_name,
            settings.mongodb_connect_timeout_ms,
            require_replica_set=settings.mongodb_require_replica_set,
        )
        try:
            await SwarmService(mongo.database).advance_ready()
        finally:
            await mongo.close()

    asyncio.run(run())


@celery_app.task(name="combined_ws_workers.celery_app.relay_workflow_notifications", ignore_result=True)
def relay_workflow_notifications(member: str | None = None) -> None:
    settings = get_settings()
    if not settings.workflow_pubsub_enabled:
        return

    async def run() -> None:
        mongo = MongoClientManager(
            settings.mongodb_uri.get_secret_value(),
            settings.mongodb_db_name,
            settings.mongodb_connect_timeout_ms,
            require_replica_set=settings.mongodb_require_replica_set,
        )
        redis = RedisClientManager(settings.redis_url.get_secret_value())
        try:
            await relay_events(
                mongo.database,
                cast(Publisher, redis.connect()),
                settings.workflow_event_namespace,
                member=member,
                members=settings.workflow_relay_members,
            )
        finally:
            await asyncio.gather(redis.close(), mongo.close())

    asyncio.run(run())
