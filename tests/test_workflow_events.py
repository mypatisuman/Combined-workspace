"""Offline workflow event replay and Pub/Sub relay checks."""

import asyncio

import pytest
from combined_ws_api.main import create_app
from combined_ws_core.config import Settings
from combined_ws_mcp.dev_server import _MockAsyncDb
from combined_ws_rag.workflow_events import (
    RELAY_PARTITIONS,
    channel_name,
    event_page,
    event_record,
    relay_events,
    relay_owner,
    workflow_transition,
)
from fastapi.testclient import TestClient
from redis.exceptions import ConnectionError as RedisConnectionError
from starlette.websockets import WebSocketDisconnect
from test_knowledge_graph import PATH, WORKSPACE, fixture_database


def seeded_workflow(mongo):
    mongo.agent_workflows.insert_one(
        {
            "_id": "run_events",
            "workspace_id": WORKSPACE,
            "project_id": "proj_sw_dev",
            "branch_id": "br_frontend",
            "actor_user_id": "usr_alice",
            "status": "queued",
            "event_pending": True,
            "event_cursor": 1,
            "events": [event_record("workflow_created", "queued")],
            "tasks": [],
            "model_planned": False,
        }
    )


def test_websocket_replays_authorized_workflow_and_resumes_at_cursor() -> None:
    mongo = fixture_database()
    seeded_workflow(mongo)
    app = create_app(settings=Settings(app_env="test"), db_override=_MockAsyncDb(mongo))
    token = app.state.oauth.issue_tokens(user_id="usr_alice", client_id="test", scope="mcp:read")[
        "access_token"
    ]
    stranger = app.state.oauth.issue_tokens(user_id="usr_bob", client_id="test", scope="mcp:read")[
        "access_token"
    ]
    url = f"{PATH}/br_frontend/agent-runs/run_events/workflow"
    headers = {"Authorization": f"Bearer {token}"}
    with TestClient(app) as client:
        first = client.get(f"{url}/events", headers=headers).json()
        assert [e["sequence"] for e in first["events"]] == [1]
        assert client.get(f"{url}/events", headers={"Authorization": f"Bearer {stranger}"}).status_code == 404
        with client.websocket_connect(f"{url}/events/ws", headers={"Origin": "http://localhost:3000"}) as ws:
            ws.send_json({"token": token})
            assert ws.receive_json()["cursor"] == 1
            assert client.post(f"{url}/cancel", headers=headers).status_code == 200
            terminal = ws.receive_json()
            assert terminal["status"] == "cancelled"
            assert [e["sequence"] for e in terminal["events"]] == [2]
        with client.websocket_connect(f"{url}/events/ws?after=1", headers=headers) as ws:
            assert [e["sequence"] for e in ws.receive_json()["events"]] == [2]

        with pytest.raises(WebSocketDisconnect) as rejected, client.websocket_connect(
            f"{url}/events/ws", headers={"Origin": "https://untrusted.example"}
        ):
            pass
        assert rejected.value.code == 1008

        with client.websocket_connect(f"{url}/events/ws") as ws:
            ws.send_bytes(b"unusable first frame")
            with pytest.raises(WebSocketDisconnect) as malformed:
                ws.receive_json()
            assert malformed.value.code == 1008


def test_relay_keeps_failed_or_concurrently_updated_events_pending() -> None:
    mongo = fixture_database()
    seeded_workflow(mongo)
    db = _MockAsyncDb(mongo)

    class Relay:
        offline = True

        async def publish(self, channel: str, cursor: str) -> int:
            assert channel == channel_name("test", WORKSPACE, "run_events")
            if self.offline:
                raise RedisConnectionError()
            if cursor == "1":
                mongo.agent_workflows.update_one(
                    {"_id": "run_events"},
                    workflow_transition({"status": "running"}, "worker_acquired"),
                )
            return 1

    publisher = Relay()
    assert asyncio.run(relay_events(db, publisher, "test")) == 0  # type: ignore[arg-type]
    assert mongo.agent_workflows.find_one({})["event_pending"]
    publisher.offline = False
    assert asyncio.run(relay_events(db, publisher, "test")) == 1  # type: ignore[arg-type]
    assert mongo.agent_workflows.find_one({})["event_pending"]
    assert asyncio.run(relay_events(db, publisher, "test")) == 1  # type: ignore[arg-type]
    assert not mongo.agent_workflows.find_one({})["event_pending"]


def test_evicted_and_future_cursors_reset_to_the_retained_tail() -> None:
    row = {"event_cursor": 100, "status": "complete", "events": [event_record("done", "complete")]}
    for cursor in (0, 101):
        page = event_page(row, cursor)
        assert page["reset"] is True
        assert [event["sequence"] for event in page["events"]] == [100]


def test_rendezvous_pool_routes_only_owned_notifications_and_recovers_legacy() -> None:
    original = ("a", "b")
    expanded = (*original, "c")
    for partition in range(RELAY_PARTITIONS):
        assert relay_owner(partition, expanded) in {relay_owner(partition, original), "c"}

    mongo = fixture_database()
    seeded_workflow(mongo)
    partition = next(index for index in range(RELAY_PARTITIONS) if relay_owner(index, original) == "b")
    mongo.agent_workflows.insert_one(
        {
            "_id": "partitioned",
            "workspace_id": WORKSPACE,
            "event_cursor": 1,
            "event_pending": True,
            "event_partition": partition,
        }
    )
    db = _MockAsyncDb(mongo)
    published: list[str] = []

    class Relay:
        async def publish(self, channel: str, cursor: str) -> int:
            published.append(channel)
            return 1

    assert asyncio.run(relay_events(db, Relay(), "test", member="b", members=original)) == 1  # type: ignore[arg-type]
    assert asyncio.run(relay_events(db, Relay(), "test", member="a", members=original)) == 1  # type: ignore[arg-type]
    assert published == [
        channel_name("test", WORKSPACE, "partitioned"),
        channel_name("test", WORKSPACE, "run_events"),
    ]


def test_beat_schedules_default_and_dedicated_relay_queues(monkeypatch: pytest.MonkeyPatch) -> None:
    from combined_ws_workers import celery_app

    settings = Settings(app_env="test", workflow_pubsub_enabled=True)
    monkeypatch.setattr(celery_app, "get_settings", lambda: settings)
    single = celery_app.create_celery_app().conf.beat_schedule["relay-workflow-notifications"]
    assert single["args"] == (None,)
    assert "queue" not in single["options"]

    def pooled_settings() -> Settings:
        return Settings(app_env="test", workflow_pubsub_enabled=True, workflow_relay_pool="primary, overflow")

    monkeypatch.setattr(celery_app, "get_settings", pooled_settings)
    schedule = celery_app.create_celery_app().conf.beat_schedule
    for name in ("primary", "overflow"):
        task = schedule[f"relay-workflow-notifications.{name}"]
        assert task["args"] == (name,)
        assert task["options"]["queue"] == f"workflow-events.{name}"
