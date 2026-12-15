# Combined WS — MongoDB Indexes & Search Indexes (`docs/MONGODB_INDEXES.md`)

**Document Version:** 1.0.0  
**Last Updated:** 2026-11-29  
**B-Tree Migration Source:** [m0002_core_collections_and_indexes.py](file:///d:/Work/combined%20workspace/scripts/migrations/versions/m0002_core_collections_and_indexes.py)  
**Search/Vector Index Source:** [search_indexes.py](file:///d:/Work/combined%20workspace/scripts/indexes/search_indexes.py)  

---

## 1. B-Tree Unique, Compound & Partial Indexes

| Collection | Index Name | Keys & Options | Purpose |
| :--- | :--- | :--- | :--- |
| `schema_migrations` | `uniq_schema_migrations_version` | `(version: 1)`, `unique` | Prevent duplicate migration runs |
| `users` | `uniq_users_email` | `(email: 1)`, `unique` | Account email uniqueness |
| `users` | `uniq_users_oidc_subject_partial` | `(oidc_subject: 1)`, `unique`, partial (`string`) | OIDC identity uniqueness |
| `workspaces` | `uniq_workspaces_slug` | `(slug: 1)`, `unique` | Unique workspace slugs |
| `workspace_members` | `uniq_workspace_member` | `(workspace_id: 1, user_id: 1)`, `unique` | Single membership per user/workspace |
| `roles` | `uniq_role_name` | `(workspace_id: 1, name: 1)`, `unique` | Unique role name per workspace |
| `permissions` | `uniq_permission_code` | `(code: 1)`, `unique` | Canonical permission keys |
| `projects` | `uniq_active_project_slug` | `(workspace_id: 1, slug: 1)`, `unique`, partial (`status != deleted`) | Allow slug reuse after deletion |
| `branches` | `uniq_active_branch_slug` | `(workspace_id: 1, project_id: 1, slug: 1)`, `unique`, partial (`status != deleted`) | Unique active branch slug per project |
| `branches` | `idx_branch_ancestors` | `(workspace_id: 1, ancestor_ids: 1)` | Fast subtree/ancestor scope resolution |
| `provider_connections` | `uniq_provider_connection` | `(workspace_id: 1, user_id: 1, provider: 1, connection_mode: 1)`, `unique` | Single connection record per mode |
| `provider_project_mappings` | `uniq_provider_project_ref` | `(workspace_id: 1, provider: 1, external_project_ref: 1)`, `unique` | Deterministic native project lookup |
| `provider_conversation_mappings` | `uniq_provider_conv_ref` | `(workspace_id: 1, provider: 1, external_conversation_id: 1)`, `unique` | Deterministic native thread lookup |
| `conversations` | `idx_conv_branch_recent` | `(workspace_id: 1, project_id: 1, branch_id: 1, last_message_at: -1)` | Recent branch conversations |
| `messages` | `uniq_message_seq_rev` | `(workspace_id: 1, conversation_id: 1, sequence_num: 1, revision: -1)`, `unique` | Ordered messages & edit revisions |
| `ingestion_events` | `uniq_ingestion_idempotency` | `(workspace_id: 1, provider: 1, idempotency_key: 1)`, `unique` | Idempotent event deduplication |
| `memories` | `idx_memories_scope_status` | `(workspace_id: 1, project_id: 1, branch_id: 1, approval_status: 1)` | Scoped active memory queries |
| `memories` | `idx_memories_content_hash` | `(workspace_id: 1, project_id: 1, content_hash: 1)` | Exact duplicate detection |
| `memory_versions` | `uniq_memory_version` | `(workspace_id: 1, memory_id: 1, version: -1)`, `unique` | Immutable version history |
| `memory_sources` | `idx_memory_sources_lookup` | `(workspace_id: 1, memory_id: 1, provider: 1)` | Multi-provider provenance lookup |
| `memory_embeddings` | `uniq_memory_embedding_model_ver` | `(workspace_id: 1, memory_id: 1, embedding_model_id: 1, embedding_version: 1)`, `unique` | Prevent mixed-model duplicate vectors |
| `memory_relationships` | `idx_mem_rel_source` / `_target` | `(workspace_id: 1, project_id: 1, source/target_memory_id: 1)` | Relationship traversal |
| `project_decisions` | `uniq_active_project_decision_key` | `(workspace_id: 1, project_id: 1, decision_key: 1)`, `unique`, partial (`status == active`) | Enforce single active decision per key |
| `conflicts` | `idx_conflicts_project_status` | `(workspace_id: 1, project_id: 1, status: 1)` | Open conflict queue |
| `consent_records` | `uniq_consent_record` | `(workspace_id: 1, user_id: 1, provider: 1, capture_mode: 1)`, `unique` | Authoritative consent lookup |
| `sync_jobs` | `uniq_sync_job_idempotency` | `(workspace_id: 1, idempotency_key: 1)`, `unique` | Idempotent background jobs |
| `deletion_requests` | `uniq_deletion_idempotency` | `(workspace_id: 1, idempotency_key: 1)`, `unique` | Idempotent deletion tracking |
| `retrieval_traces`, `audit_logs`, `sync_events`, `artifacts` | Tenant + time/status compound indexes | `(workspace_id: 1, ...)` | Fast scoped observability & audit queries |

---

## 2. MongoDB Search & Vector Search Indexes

Provisioned programmatically via `SearchIndexModel` + `create_search_index` in [search_indexes.py](file:///d:/Work/combined%20workspace/scripts/indexes/search_indexes.py) (requires **MongoDB Atlas** or **`mongodb/mongodb-atlas-local`** running `mongot`):

1. **`memory_embeddings.memories_vector_idx` (`type: "vectorSearch"`):**
   - Vector field: `vector` (`similarity: "cosine"`, configurable `numDimensions`, default `1536`).
   - Mandatory pre-filters: `workspace_id`, `project_id`, `branch_id`, `approval_status`, `embedding_model_id`, `embedding_version`, `indexing_status`.
2. **`memories.memories_text_idx` (`type: "search"`):**
   - Token filters: `workspace_id`, `project_id`, `branch_id`, `approval_status`, `category`, `scope`, `source_provider`.
   - Full-text fields: `title`, `content`, `tags`.
3. **`messages.messages_text_idx` (`type: "search"`):**
   - Token/boolean filters: `workspace_id`, `project_id`, `branch_id`, `conversation_id`, `provider`, `is_deleted`.
   - Full-text field: `content`.

> **Verification Status:** Live `mongot` index creation & `$vectorSearch`/`$search` execution remain **Unverified** until Docker (`mongodb/mongodb-atlas-local`) or a MongoDB Atlas cluster is available.

## Operational indexes

Migration `0008` adds `idx_memories_reconcile_cursor` and `idx_decisions_reconcile_cursor` for status-filtered reconciliation ordered by `_id`, and `idx_artifact_scope_listing` for project artifact listings. Verify representative query plans before applying this migration to a production deployment.
