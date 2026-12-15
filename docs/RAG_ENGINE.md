# Combined WS — Hierarchical Hybrid RAG Engine (`docs/RAG_ENGINE.md`)

**Document Version:** 1.0.0  
**Last Updated:** 2026-12-02  
**Phase:** Phase 06 — MongoDB Hierarchical Hybrid RAG Engine  
**Code Modules:** [rag.py](file:///d:/Work/combined%20workspace/packages/contracts/src/combined_ws_contracts/rag.py), [apps/api/app/services/rag_engine/](file:///d:/Work/combined%20workspace/apps/api/app/services/rag_engine/__init__.py)  

---

## 1. Architecture Overview

The Combined WS Hierarchical Hybrid RAG Engine executes a 20-step, MongoDB-backed retrieval pipeline designed to return **authorized**, **temporally valid**, **conflict-aware**, **provenance-grounded**, and **token-budgeted** Context Packages across ChatGPT, Claude, and Gemini origins.

---

## 2. Retrieval Pipeline Stages

1. **Scope & Query Analysis ([scope_resolver.py](file:///d:/Work/combined%20workspace/apps/api/app/services/rag_engine/scope_resolver.py)):**
   - Enforces `TenantScope` project and branch permissions.
   - Resolves hierarchical scopes in precedence order:
     1. Active `conversation_id`
     2. Active `branch_id`
     3. Ancestor branches (`ancestor_ids`)
     4. Cross-branch dependencies (`depends_on_branch_ids`, intersected with caller ACLs)
     5. Shared project scope (`scope="project"`)
     6. Optional workspace scope (`scope="workspace"`) and other authorized project branches.
2. **Compatible Vector Generation & Space Isolation ([engine.py](file:///d:/Work/combined%20workspace/apps/api/app/services/rag_engine/engine.py)):**
   - Generates query vectors via `EmbeddingProvider`, restricting retrieval strictly to matching `(embedding_model_id, embedding_dimensions, embedding_version)`.
   - Never mixes incompatible embedding spaces; degrades gracefully to keyword + structured retrieval with explicit `uncertainties` notices if the embedding provider is unavailable.
3. **Hybrid Candidate Retrieval & Fusion ([retrievers.py](file:///d:/Work/combined%20workspace/apps/api/app/services/rag_engine/retrievers.py)):**
   - **Vector Search (`$vectorSearch`):** Targets `memories_vector_idx` with mandatory tenant pre-filters (`workspace_id`, `project_id`, `approval_status`, `embedding_model_id`, `embedding_version`, `indexing_status`).
   - **Full-Text Search (`$search`):** Targets `memories_text_idx` with mandatory tenant `compound.filter` predicates.
   - **Fusion:** Uses MongoDB `$rankFusion` when enabled and supported on the deployment, falling back deterministically to application-level Reciprocal Rank Fusion (`reciprocal_rank_fusion`, `k=60`).
   - **Structured Retrieval:** Queries active `project_decisions`, open `conflicts`, rejected records (for confirmed negative distinction), recent `messages`, and `sync_freshness` telemetry.
4. **Authoritative Post-Index Revalidation ([revalidator.py](file:///d:/Work/combined%20workspace/apps/api/app/services/rag_engine/revalidator.py)):**
   - Because `$search` / `$vectorSearch` indexes lag behind writes, `AuthoritativeRevalidator` re-queries `memories` by candidate ID inside `TenantScope`, dropping any cross-tenant, ACL-blocked, deleted, revoked, rejected, superseded (unless `include_historical=True`), or temporally expired (`valid_from` / `valid_to`) items.
5. **Hierarchical Reranking & Relationship Expansion ([reranker.py](file:///d:/Work/combined%20workspace/apps/api/app/services/rag_engine/reranker.py)):**
   - Boosts active branch > ancestor branch > dependency branch > shared project > other branches, plus decision/procedural priority and multi-channel consensus.
   - Expands 1-hop authorized `memory_relationships` after verifying both endpoints are active inside the caller's workspace/project.
6. **Context Package Assembly & Trace Persistence ([assembler.py](file:///d:/Work/combined%20workspace/apps/api/app/services/rag_engine/assembler.py)):**
   - Packs `ContextPackage` strictly within `max_tokens` (`context_token_count <= max_tokens_budget`), attaching `memory_versions`, `source_provider_references`, `conflicts`, `uncertainties`, `missing_knowledge_notes`, `confirmed_negative_notes`, `untrusted_content_notice`, and `retrieval_trace_id` persisted to `retrieval_traces`.

---

## 3. Live Deployment Notes

- **MongoDB Atlas / `mongodb-atlas-local` (`mongot`):** `$vectorSearch`, `$search`, and `$rankFusion` pipelines are constructed and unit-tested, while live `mongot` execution remains **Unverified** until connected to Docker (`mongodb/mongodb-atlas-local`) or a MongoDB Atlas cluster.
- **Fallback Mode:** On self-managed or test environments without `mongot`, `MongoHybridRetriever` and `HierarchicalHybridRAGEngine` fall back deterministically to scoped vector cosine scans, token-overlap search, and application-level RRF without weakening tenant isolation or post-index revalidation.

## 4. Subtree retrieval, project comparison, and adaptive follow-up

- Pass `include_descendants: true` with a branch ID to include its authorized descendants along with the existing ancestor and dependency scopes. Omit it for normal branch retrieval. The branch, its relationships, and descendants are resolved from the same tenant and project. Returned context includes `searched_branch_ids`.
- Pass `compare_project_ids` to MCP `retrieve_context` to compare up to three additional projects in the same workspace. Each project is authorized and retrieved independently. The response contains one context package per project and divides the token budget among them.
- Pass `agentic: true` to opt into the initial deterministic adaptive controller. If the first pass finds no authorized memory hits, it can split identifiers such as `cursorPagination` or `cursor_pagination` and retry keyword retrieval in the same scope. If memory hits contain no evidence from the resolved dependencies, it can search those dependencies directly. Each follow-up runs at most once with a two-second deadline. The response and stored trace record the actions. Model-planned follow-ups and evaluation benchmarks are pending.
- The RAG MCP tools respect a server-stored `allowed_branch_ids` on workspace membership when present. This grant is scoped to the retrieval tools. General branch permissions across other tools and management interfaces remain pending.
- Set `RAG_MONGODB_SEARCH_ENABLED=true` only after confirming that the configured deployment supports the required MongoDB Search and Vector Search indexes. Opt into the OpenAI query adapter with `OPENAI_API_KEY` and `RAG_OPENAI_EMBEDDING_VERSION` matching the stored 1536-dimensional `text-embedding-3-small` vectors. The adapter sends authorized query text to OpenAI. This configuration does not generate or migrate stored embeddings. Live index and provider verification is pending.
- Local environment check on 2026-12-06 confirmed a successful MongoDB ping. Both search-index listings returned MongoDB error 31082 (`SearchNotEnabled`), so indexed retrieval requires a search-enabled deployment for verification.

## 5. Opt-in graph routing

For MCP `retrieve_context`, set `graph_routing: true` with a selected `branch_id`, a single project, and at least 800 context tokens. The agent-run REST endpoint accepts the same flag. Optional `handoff_memory_id` names a previously approved memory to anchor indirect continuation. Its tenant, project, branch and active version are checked before use. An unavailable or unauthorized handoff gives the same clarification result.

Graph mode returns a routing outcome, optional source paths with visible endpoints, and budgeted context packages. Existing MCP callers keep their original response shape when graph mode is off. Graph workers use MongoDB relationship records and receive exact, bounded memory IDs within one branch each. If a query is unresolved or no matching evidence is verified, graph mode returns no context packages. See the [cross-provider routing plan](ARCHITECTURE.md#14-cross-provider-continuation-and-graph-based-agent-routing).

## 6. Retrieval caching implementation plan

1. Cache compatible query embeddings for repeated queries. Include the workspace, exact validated query, provider, model, dimension, and embedding version in the key.
2. Cache short-lived application-fused candidate metadata. Include actor, workspace, project, role, current grants, resolved branch scope, query options, and embedding space in the key. Cache IDs, versions, scores and retrieval channels.
3. Keep MongoDB authoritative. Resolve permissions and branch scope before any cache read. Revalidate every cached candidate and refresh the search when an entry fails a version, status, validity or scope check. Fetch structured decisions, conflicts, sources and conversation context fresh. Historical and session-bound candidate retrieval bypasses the cache.
4. Keep the cache optional. Apply bounded Redis deadlines, treat unavailable or invalid entries as misses, and record embedding hits, candidate hits and refreshes in MongoDB retrieval traces. Resume checkpoints continue to use MongoDB. Answer text, complete context packages, and workflow plans are excluded from the cache.

Set `RAG_CACHE_ENABLED=true` with a non-placeholder `APP_SECRET_KEY` of at least 32 characters. Default TTLs are 900 seconds for embeddings and 30 seconds for candidates. Use `RAG_CACHE_NAMESPACE` to distinguish deployments that share Redis and the same database name. Keys are HMAC-derived and cached values are integrity-checked. Redis should remain private because vectors and candidate metadata are stored there. Newly added evidence may take up to the candidate TTL to appear in a repeated search when every previously cached hit remains valid.
