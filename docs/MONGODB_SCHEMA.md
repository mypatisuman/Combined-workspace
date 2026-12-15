# Combined WS — MongoDB Document Schemas (`docs/MONGODB_SCHEMA.md`)

**Document Version:** 1.0.0  
**Last Updated:** 2026-11-29  
**Pydantic Source:** [models.py](file:///d:/Work/combined%20workspace/packages/contracts/src/combined_ws_contracts/models.py)  
**MongoDB `$jsonSchema` Source:** [json_schemas.py](file:///d:/Work/combined%20workspace/apps/api/app/db/json_schemas.py)  

---

## 1. Common Envelope Fields

All 27 domain collections enforce `validationLevel: "strict"` and `validationAction: "error"` via `$jsonSchema` (in real MongoDB instances) and `ConfigDict(extra="forbid")` in Pydantic v2:

| Field | BSON Type | Description |
| :--- | :--- | :--- |
| `_id` | `string` | Prefixed UUID identifier (`usr_*`, `ws_*`, `proj_*`, `br_*`, `conv_*`, `msg_*`, `mem_*`, `dec_*`, etc.) |
| `schema_version` | `int` (`>= 1`) | Controlled document schema version (`1` in Phase 04) |
| `created_at` | `date` | UTC creation timestamp |
| `updated_at` | `date` | UTC modification timestamp |
| `version` | `int` (`>= 1`) | Optimistic concurrency token (on `projects`, `branches`, `memories`, `memory_versions`, `project_decisions`) |

---

## 2. Canonical 28 Collections Summary

| # | Collection | Purpose & Key Fields |
| :--- | :--- | :--- |
| 1 | `users` | Account identity (`email`, `display_name`, `password_hash`, `oidc_subject`, `is_active`). |
| 2 | `workspaces` | Personal/organization tenants (`name`, `slug`, `kind`, `owner_user_id`, `is_archived`). |
| 3 | `workspace_members` | Tenant membership & RBAC (`workspace_id`, `user_id`, `role`, `allowed_project_ids`, `status`). |
| 4 | `roles` | Custom/system workspace role definitions (`workspace_id`, `name`, `permissions`, `is_system`). |
| 5 | `permissions` | Canonical permission catalog (`code`, `resource`, `action`, `description`). |
| 6 | `projects` | External unified projects (`workspace_id`, `name`, `slug`, `description`, `version`, `status`). |
| 7 | `branches` | Hierarchical branches (`project_id`, `parent_branch_id`, `ancestor_ids`, `depth`, `depends_on_branch_ids`, `primary_provider`, `version`, `status`). |
| 8 | `provider_connections` | User/workspace provider links (`provider`, `connection_mode`, `encrypted_credentials_ref`, `status`). |
| 9 | `provider_project_mappings` | Native-to-external project mapping (`project_id`, `provider`, `external_project_ref`, `external_project_label`, `default_branch_id`). |
| 10 | `provider_conversation_mappings` | Native-to-external thread mapping (`branch_id`, `conversation_id`, `provider`, `external_conversation_id`, `external_url`). |
| 11 | `conversations` | Logical cross-platform conversations (`branch_id`, `title`, `providers_seen`, `origin`, `message_count`, `last_message_at`, `status`). |
| 12 | `messages` | Bounded individual message turns (`conversation_id`, `sequence_num`, `revision`, `role`, `provider`, `origin`, `content`, `content_hash`, `is_deleted`). |
| 13 | `ingestion_events` | Idempotent raw capture log (`provider`, `origin`, `idempotency_key`, `payload_hash`, `processing_status`). |
| 14 | `memories` | Extracted reusable knowledge (`category`, `scope`, `title`, `content`, `content_hash`, `source_provider`, `version`, `approval_status`, `valid_from`, `valid_to`, `tags`, `embedding_model_id`, `embedding_version`). |
| 15 | `memory_versions` | Immutable version snapshots (`memory_id`, `version`, `content`, `approval_status`, `changed_by_user_id`, `change_reason`, `supersedes_version_id`). |
| 16 | `memory_sources` | Provenance links (`memory_id`, `memory_version`, `provider`, `origin`, `conversation_id`, `message_id`, `ingestion_event_id`, `excerpt`). |
| 17 | `memory_embeddings` | Derived vectors (`memory_id`, `memory_version`, `approval_status`, `embedding_provider`, `embedding_model_id`, `embedding_dimensions`, `embedding_version`, `source_content_hash`, `vector`, `indexing_status`). |
| 18 | `memory_relationships` | Directed knowledge edges (`source_memory_id`, `target_memory_id`, `relation_type`, `created_by_user_id`). |
| 19 | `project_decisions` | Versioned governed decisions (`decision_key`, `title`, `statement`, `rationale`, `source_provider`, `version`, `status`, `approved_by_user_id`, `supersedes_decision_id`). |
| 20 | `conflicts` | Contradiction queue (`existing_entity_type`, `existing_entity_id`, `candidate_memory_id`, `reason`, `severity`, `status`, `resolution_strategy`). |
| 21 | `artifacts` | Uploaded project files (`filename`, `content_type`, `byte_size`, `sha256`, `s3_key`, `uploaded_by_user_id`, `status`). |
| 22 | `consent_records` | Explicit capture/write consent (`user_id`, `provider`, `capture_mode`, `granted`, `granted_at`, `revoked_at`). |
| 23 | `sync_jobs` | Durable Celery sync/governance jobs (`job_type`, `idempotency_key`, `status`, `attempt_count`, `max_attempts`, `last_error`). |
| 24 | `sync_events` | Detailed sync attempt log (`sync_job_id`, `event_type`, `status`, `detail`). |
| 25 | `retrieval_traces` | RAG observability (`project_id`, `branch_id`, `actor_user_id`, `query_text`, `candidate_count`, `returned_memory_ids`, `revalidation_dropped_count`, `token_count`, `latency_ms`). |
| 26 | `audit_logs` | Immutable security & governance trail (`workspace_id`, `actor_user_id`, `action`, `resource_type`, `resource_id`, `outcome`, `metadata`). |
| 27 | `deletion_requests` | Verifiable deletion jobs (`target_type`, `target_id`, `idempotency_key`, `status`, `purged_counts`, `completed_at`). |
| 28 | `schema_migrations` | Applied migration tracking (`version`, `name`, `checksum`, `applied_at`). |
