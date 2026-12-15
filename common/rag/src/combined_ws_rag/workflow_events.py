"""Atomic workflow event tails and a retryable Pub/Sub notification relay."""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from typing import Any, Protocol

from combined_ws_contracts.models import utc_now
from pymongo.asynchronous.database import AsyncDatabase
from redis.asyncio import Redis
from redis.asyncio.client import PubSub
from redis.exceptions import RedisError

TAIL_SIZE = 64
RELAY_PARTITIONS = 64


def event_record(kind: str, status: str) -> dict[str, Any]:
    return {"kind": kind, "status": status, "at": utc_now()}


def workflow_transition(fields: dict[str, Any], kind: str) -> dict[str, Any]:
    """Append to the outbox in the same atomic document write as the state transition."""
    return {
        "$set": {**fields, "event_pending": True},
        "$inc": {"event_cursor": 1},
        "$push": {"events": {"$each": [event_record(kind, fields["status"])], "$slice": -TAIL_SIZE}},
    }


def event_page(row: dict[str, Any], after: int) -> dict[str, Any]:
    events = row.get("events", [])
    cursor = row.get("event_cursor", 0)
    oldest = cursor - len(events)
    reset = after < oldest or after > cursor
    return {
        "cursor": cursor,
        "reset": reset,
        "status": row["status"],
        "events": [
            {**event, "sequence": sequence}
            for sequence, event in enumerate(events, start=oldest + 1)
            if sequence > (oldest if reset else after)
        ],
    }


def channel_name(namespace: str, workspace: str, run: str) -> str:
    digest = hashlib.sha256(json.dumps([namespace, workspace, run]).encode()).hexdigest()
    return f"cws:workflow:v1:{digest}"


def relay_partition(workspace: str, run: str) -> int:
    digest = hashlib.sha256(json.dumps([workspace, run]).encode()).digest()
    return int.from_bytes(digest[:8]) % RELAY_PARTITIONS


def relay_owner(partition: int, members: tuple[str, ...]) -> str:
    return max(members, key=lambda member: hashlib.sha256(f"{partition}:{member}".encode()).digest())


class Publisher(Protocol):
    async def publish(self, channel: str, message: str) -> int: ...


async def relay_events(
    db: AsyncDatabase[dict[str, Any]],
    publisher: Publisher,
    namespace: str,
    *,
    member: str | None = None,
    members: tuple[str, ...] = (),
) -> int:
    """Publish wakeups. MongoDB remains the replay source even with a missed notification."""
    jobs = db["agent_workflows"]
    query: dict[str, Any] = {"event_pending": True}
    if members:
        if member not in members:
            raise ValueError("Relay member is absent from the configured pool.")
        partitions: list[int | None] = [
            index for index in range(RELAY_PARTITIONS) if relay_owner(index, members) == member
        ]
        if member == min(members):
            partitions.append(None)
        query["event_partition"] = {"$in": partitions}
    rows = (
        await jobs.find(
            query,
            {"_id": 1, "workspace_id": 1, "event_cursor": 1},
        )
        .sort("_id", 1)
        .limit(50)
        .to_list(length=50)
    )
    delivered = 0
    for row in rows:
        cursor = row["event_cursor"]
        try:
            async with asyncio.timeout(0.5):
                await publisher.publish(channel_name(namespace, row["workspace_id"], row["_id"]), str(cursor))
        except (RedisError, OSError, TimeoutError):
            break
        await jobs.update_one(
            {
                "_id": row["_id"],
                "workspace_id": row["workspace_id"],
                "event_cursor": cursor,
                "event_pending": True,
            },
            {"$set": {"event_pending": False}},
        )
        delivered += 1
    return delivered


@asynccontextmanager
async def subscribe(redis: Redis | None, channel: str) -> AsyncIterator[PubSub | None]:
    subscription = None
    ready = None
    try:
        if redis is not None:
            subscription = redis.pubsub(ignore_subscribe_messages=True)
            with suppress(RedisError, OSError, TimeoutError):
                async with asyncio.timeout(0.25):
                    await subscription.subscribe(channel)
                ready = subscription
        yield ready
    finally:
        if subscription is not None:
            with suppress(RedisError, OSError, TimeoutError):
                async with asyncio.timeout(0.25):
                    await subscription.aclose()


async def wait_for_notification(subscription: PubSub | None) -> None:
    if subscription is not None:
        try:
            async with asyncio.timeout(1):
                if await subscription.get_message(timeout=1):
                    return
        except (RedisError, OSError, TimeoutError):
            pass
    await asyncio.sleep(1)
