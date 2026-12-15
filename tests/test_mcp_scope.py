import asyncio

import mongomock
import pytest
from combined_ws_db.errors import ReferentialIntegrityError, TenantIsolationError
from combined_ws_mcp.dev_server import _MockAsyncDb
from combined_ws_mcp.gateway.service import MCPGatewayService
from combined_ws_mcp.protocols import (
    CreateHandoffInput,
    GetMemoryHistoryInput,
    GetMemoryInput,
    GetSyncStatusInput,
    ListBranchesInput,
    ListProjectsInput,
    MCPCallerContext,
    ProposeDecisionUpdateInput,
    ProposeMemoryInput,
    RecordInteractionInput,
    ReportConflictInput,
    ResolveConversationInput,
    RetrieveContextInput,
)

from scripts.seed.seed_demo import seed_demo

WORKSPACE = "ws_demo_org"
PROJECT = "proj_sw_dev"
BRANCH = "br_backend_auth"
CALLER = MCPCallerContext("usr_alice", "scope-test", frozenset({"mcp:read", "mcp:write"}), "token")


@pytest.fixture
def gateway():
    mongo = mongomock.MongoClient()["scope_test"]
    seed_demo(mongo)
    mongo.projects.insert_one(
        {
            "_id": "hidden-project",
            "workspace_id": WORKSPACE,
            "status": "active",
            "name": "Hidden project",
            "slug": "hidden-project",
        }
    )
    mongo.workspace_members.update_one(
        {"user_id": CALLER.actor_user_id, "workspace_id": WORKSPACE},
        {"$set": {"allowed_project_ids": [PROJECT], "allowed_branch_ids": [BRANCH]}},
    )
    return MCPGatewayService(_MockAsyncDb(mongo)), mongo


def test_scoped_discovery_and_mappings(gateway) -> None:
    service, mongo = gateway

    async def exercise() -> None:
        projects = await service.list_projects(CALLER, ListProjectsInput(workspace_id=WORKSPACE))
        assert [row["project_id"] for row in projects["projects"]] == [PROJECT]
        branches = await service.list_branches(
            CALLER, ListBranchesInput(workspace_id=WORKSPACE, project_id=PROJECT)
        )
        assert [row["branch_id"] for row in branches["branches"]] == [BRANCH]
        assert branches["branches"][0]["parent_branch_id"] is None
        assert branches["branches"][0]["depends_on_branch_ids"] == []

        hidden = ResolveConversationInput(
            workspace_id=WORKSPACE,
            provider="chatgpt",
            external_conversation_id="c-chatgpt-demo-001",
            external_project_ref="chatgpt-proj-arch-01",
        )
        assert not (await service.resolve_conversation(CALLER, hidden))["resolved"]
        permitted = ResolveConversationInput(
            workspace_id=WORKSPACE,
            provider="claude",
            external_conversation_id="claude-demo-002",
        )
        result = await service.resolve_conversation(CALLER, permitted)
        assert result["branch_id"] == BRANCH and result["conversation_id"] == "conv_claude_backend"
        mongo.conversations.update_one({"_id": "conv_claude_backend"}, {"$set": {"status": "archived"}})
        assert not (await service.resolve_conversation(CALLER, permitted))["resolved"]

        with pytest.raises(TenantIsolationError):
            await service.resolve_conversation(CALLER, permitted.model_copy(update={"branch_id": "br_arch"}))

    asyncio.run(exercise())


def test_scoped_memory_contents_history_and_source_conversation(gateway) -> None:
    service, mongo = gateway
    mongo.memory_sources.insert_one(
        {
            "_id": "hidden-source",
            "workspace_id": WORKSPACE,
            "project_id": PROJECT,
            "memory_id": "mem_backend_oauth",
            "memory_version": 1,
            "provider": "chatgpt",
            "origin": "native_observed",
            "conversation_id": "conv_chatgpt_arch",
        }
    )

    async def exercise() -> None:
        for memory_id in ("mem_arch_mongo", "unknown-memory"):
            hidden = await service.get_memory(
                CALLER, GetMemoryInput(workspace_id=WORKSPACE, memory_id=memory_id)
            )
            assert hidden == {"found": False, "memory": None}
            history = await service.get_memory_history(
                CALLER,
                GetMemoryHistoryInput(workspace_id=WORKSPACE, memory_id=memory_id),
            )
            assert history == {"found": False, "versions": []}

        visible = await service.get_memory(
            CALLER, GetMemoryInput(workspace_id=WORKSPACE, memory_id="mem_backend_oauth")
        )
        assert visible["found"]
        assert {source["conversation_id"] for source in visible["sources"]} == {"conv_claude_backend"}
        with pytest.raises(ReferentialIntegrityError):
            await service.retrieve_context(
                CALLER,
                RetrieveContextInput(
                    workspace_id=WORKSPACE,
                    project_id=PROJECT,
                    branch_id=BRANCH,
                    conversation_id="conv_chatgpt_arch",
                    query="Database architecture",
                ),
            )

    asyncio.run(exercise())


def test_scoped_mutations_deny_hidden_branches_and_conflict_references(gateway) -> None:
    service, mongo = gateway

    async def exercise() -> None:
        with pytest.raises(TenantIsolationError):
            await service.record_interaction(
                CALLER,
                RecordInteractionInput(
                    workspace_id=WORKSPACE,
                    project_id=PROJECT,
                    branch_id="br_arch",
                    provider="chatgpt",
                    content="unauthorized turn",
                    idempotency_key="mcp-scope-test",
                ),
            )
        with pytest.raises(TenantIsolationError):
            await service.propose_memory(
                CALLER,
                ProposeMemoryInput(
                    workspace_id=WORKSPACE,
                    project_id=PROJECT,
                    branch_id=BRANCH,
                    scope="project",
                    provider="claude",
                    title="Cross-branch publication",
                    content="Unauthorized project proposal",
                ),
            )
        with pytest.raises(TenantIsolationError):
            await service.create_handoff(
                CALLER,
                CreateHandoffInput(
                    workspace_id=WORKSPACE,
                    project_id=PROJECT,
                    source_branch_id=BRANCH,
                    target_branch_id="br_arch",
                    source_provider="claude",
                    target_provider="chatgpt",
                    summary="Unauthorized handoff",
                ),
            )
        with pytest.raises(ReferentialIntegrityError):
            await service.report_conflict(
                CALLER,
                ReportConflictInput(
                    workspace_id=WORKSPACE,
                    project_id=PROJECT,
                    branch_id=BRANCH,
                    existing_entity_type="memory",
                    existing_entity_id="mem_backend_oauth",
                    candidate_memory_id="mem_arch_mongo",
                    reason="Hidden evidence",
                ),
            )

    initial = {
        name: mongo[name].count_documents({}) for name in ("ingestion_events", "memories", "conflicts")
    }
    asyncio.run(exercise())
    assert initial == {name: mongo[name].count_documents({}) for name in initial}


def test_sync_status_counts_only_scoped_jobs_and_denies_forbidden_project(gateway) -> None:
    service, mongo = gateway
    mongo.sync_jobs.insert_many(
        [
            *(
                {
                    "_id": f"job-{i}",
                    "workspace_id": WORKSPACE,
                    "project_id": PROJECT,
                    "branch_id": BRANCH,
                    "status": "queued",
                }
                for i in range(51)
            ),
            {
                "_id": "hidden-job",
                "workspace_id": WORKSPACE,
                "project_id": PROJECT,
                "branch_id": "br_arch",
                "status": "queued",
            },
            {"_id": "unscoped-job", "workspace_id": WORKSPACE, "project_id": PROJECT, "status": "running"},
        ]
    )

    async def exercise() -> None:
        result = await service.get_sync_status(
            CALLER, GetSyncStatusInput(workspace_id=WORKSPACE, project_id=PROJECT)
        )
        assert result["job_counts"]["queued"] == result["total_jobs"] == 51
        assert result["job_counts"]["running"] == 0
        with pytest.raises(TenantIsolationError):
            await service.get_sync_status(
                CALLER, GetSyncStatusInput(workspace_id=WORKSPACE, project_id="hidden-project")
            )

    asyncio.run(exercise())


def test_proposed_update_cannot_link_to_a_hidden_active_decision(gateway) -> None:
    service, mongo = gateway
    proposal = asyncio.run(
        service.propose_decision_update(
            CALLER,
            ProposeDecisionUpdateInput(
                workspace_id=WORKSPACE,
                project_id=PROJECT,
                branch_id=BRANCH,
                provider="claude",
                decision_key="primary-database",
                title="Database proposal",
                statement="A proposal open for review within the authorized branch.",
            ),
        )
    )
    assert proposal["status"] == "pending_review"
    assert not proposal["conflict_created"]
    record = mongo.project_decisions.find_one({"_id": proposal["decision_id"]})
    assert record["supersedes_decision_id"] is None
    assert mongo.project_decisions.find_one({"_id": "dec_primary_db"})["status"] == "active"
