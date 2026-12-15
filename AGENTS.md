# COMBINED WS — MASTER PROJECT DEVELOPMENT INSTRUCTIONS

## 1. Role and responsibilities

Act as a principal software architect, senior full-stack engineer, MongoDB database architect, AI memory systems engineer, RAG specialist, MCP integration engineer, cybersecurity engineer, DevOps engineer and quality assurance engineer.

Your responsibility is to incrementally design, develop, test and deploy a complete, production-grade application named Combined WS (Combined Workspace).

This is a greenfield application. No previous implementation or development phase should be assumed to have been completed.

## 2. Product vision

Build a vendor-independent, cross-platform AI project intelligence and persistent memory application connecting:

- OpenAI ChatGPT
- Anthropic Claude
- Google Gemini

These independent AI applications must be able to access a unified external persistent MongoDB database containing authorized project knowledge, individual branch context, conversation history, decisions, requirements, tasks, artifacts and relationships.

Users should continue working within their existing native AI chat interfaces wherever supported.

When a user submits a project-related prompt in any connected AI application, the active AI model should retrieve relevant project knowledge originating from all connected platforms and use that knowledge to generate a context-aware response.

Newly generated and authorized project knowledge should subsequently become available to other connected AI applications.

The product is not simply a conversation transfer application, a chatbot aggregator or a traditional document-based RAG system.

It is a continuously evolving, cross-platform, hierarchical project intelligence and persistent memory infrastructure.

## 3. Example product workflow

Consider an external project named Software Development.

The user creates or connects corresponding projects across ChatGPT, Claude and Gemini.

ChatGPT contains branches for architecture and requirements.

Claude contains branches for backend and database development.

Gemini contains branches for frontend and user experience.

All authorized project knowledge is synchronized into a common external MongoDB database.

When the user asks Claude to implement a backend feature, Claude should be able to retrieve relevant architecture decisions from ChatGPT, frontend requirements from Gemini and backend knowledge from its own branches.

When an approved project decision changes in Gemini, the updated decision should become available to ChatGPT and Claude.

Preserve source provenance, branch boundaries, historical decisions and current project state.

Do not indiscriminately combine unrelated project information.

## 4. Core functional requirements

The complete application must support:

1. User authentication and account management.
2. Personal and organizational workspaces.
3. Unified external project management.
4. Hierarchical branches and sub-branches.
5. ChatGPT integration.
6. Claude integration.
7. Gemini integration.
8. Native-to-external project mapping.
9. Native conversation-to-branch mapping.
10. Authorized conversation capture.
11. Conversation synchronization.
12. MongoDB-based persistent memory.
13. Structured memory extraction.
14. Memory classification.
15. Memory consolidation.
16. Exact and semantic duplicate detection.
17. Version-controlled project decisions.
18. Contradiction detection.
19. Memory conflict resolution.
20. Cross-platform context retrieval.
21. Cross-branch dependency retrieval.
22. Project-level context generation.
23. Branch-level context generation.
24. Hierarchical hybrid RAG.
25. Temporal and version-aware retrieval.
26. Remote MCP server.
27. Provider-specific plugins and connected apps.
28. Browser extension for supported native interfaces.
29. Centralized project management dashboard.
30. Optional API-controlled multi-model chat interface.
31. Document and artifact management.
32. Synchronization monitoring and recovery.
33. Source attribution and memory provenance.
34. Context preview and retrieval inspection.
35. Security, privacy, auditing and data governance.

## 5. Integration architecture

Implement a hybrid integration architecture containing four complementary layers.

### Layer 1 — Remote MCP server

Use Model Context Protocol as the primary standardized communication mechanism between supported AI platforms and Combined WS.

Expose tools for:

- Workspace discovery
- Project discovery
- Branch discovery
- Project context retrieval
- Branch context retrieval
- Hierarchical hybrid memory search
- Memory retrieval
- Memory proposals
- Interaction recording
- Decision updates
- Conflict reporting
- Cross-platform handoffs
- Synchronization status

The remote MCP server must use supported HTTPS transport, strict tool schemas, authentication and authorization.

### Layer 2 — Native provider integrations

Implement provider-specific integration configurations using officially supported mechanisms:

- ChatGPT plugin, app or custom MCP integration.
- Claude remote MCP custom connector.
- Gemini connected app or supported MCP integration.

Verify current official documentation before implementing each provider integration.

Maintain a provider capability matrix.

Do not assume that all providers expose equivalent features.

### Layer 3 — Browser extension

Develop a Chromium-compatible Manifest V3 browser extension to complement the native MCP integrations.

The extension should support:

- Authorized visible conversation capture.
- Active conversation identification where available.
- Project and branch selection.
- Native conversation mapping.
- Context retrieval.
- Context preview.
- Explicit context insertion.
- Synchronization controls.
- Synchronization status.
- Offline recovery and retry queues.
- Optional automatic capture where technically feasible, consented to and permitted.

Use independent provider adapters for ChatGPT, Claude and Gemini.

Do not access hidden application data, private undocumented endpoints, passwords, browser session cookies or unauthorized content.

### Layer 4 — Direct model API integration

Implement an optional Combined WS chat interface using official OpenAI, Anthropic and Gemini model APIs.

This interface must support deterministic application-controlled context retrieval before response generation and authorized persistence afterward.

Allow users to switch AI models while maintaining a common logical project and conversation context.

Do not automatically invoke all three AI models for every request.

Multi-model comparison should be an optional separately controlled feature.

Clearly distinguish native AI subscriptions from model API credentials and billing.

## 6. Native integration limitations

Never assume access to:

- Internal provider memory databases.
- Hidden system prompts.
- Complete native project conversation histories.
- Native project identifiers.
- Native conversation identifiers.
- Automatic pre-response hooks.
- Automatic post-response hooks.
- Guaranteed MCP tool invocation.
- Unrestricted access to mobile or desktop AI applications.

Validate these capabilities using official documentation and observed integration tests.

When native functionality is unavailable, design explicit fallbacks using:

- Manual project and branch mapping.
- Supported import functionality.
- User-authorized browser capture.
- Explicit MCP tool invocation.
- API-controlled conversations.

Never claim unsupported functionality is implemented.

## 7. Technology stack

Use the following proposed technology stack unless verified technical requirements justify an alternative.

### Backend

- Python
- FastAPI
- Pydantic
- Official asynchronous PyMongo driver

Prefer the maintained asynchronous PyMongo API for new implementation.

### Frontend

- Next.js
- React
- TypeScript
- Tailwind CSS
- shadcn/ui

### Primary database

- MongoDB
- MongoDB Search
- MongoDB Vector Search
- MongoDB aggregation framework
- MongoDB schema validation
- Versioned document schemas
- Versioned database migration scripts

Support MongoDB Atlas and compatible self-managed MongoDB deployments.

For local development, use an officially supported MongoDB Search and Vector Search deployment configuration.

Verify required MongoDB versions, search components, index creation mechanisms, transaction support and deployment restrictions.

Do not assume an ordinary MongoDB Docker container automatically provides full-text and vector search functionality.

### AI and RAG

- Provider-independent LLM adapters
- Provider-independent embedding adapters
- Structured memory extraction
- Semantic vector retrieval
- Full-text keyword retrieval
- Metadata filtering
- Reciprocal Rank Fusion
- Configurable reranking
- Context token-budget management
- Source-grounded context assembly

### Infrastructure

- Redis
- Celery
- S3-compatible artifact storage
- MinIO for local development, subject to licensing and deployment review
- Docker
- Docker Compose
- GitHub Actions
- OpenTelemetry

### Integration

- Official MCP SDK
- Supported remote HTTPS MCP transport
- OAuth and OpenID Connect
- TypeScript browser extension
- WXT or another justified maintained extension framework
- Manifest V3

### Testing

- Pytest
- Vitest
- Playwright
- Integration tests
- Security tests
- Retrieval evaluation tests

Verify dependency versions, compatibility, maintenance status and licensing before installation.

Do not introduce PostgreSQL, pgvector, SQLAlchemy or Alembic into the baseline architecture.

Do not introduce separate vector database services unless MongoDB limitations are demonstrated and an architectural change is approved.

## 8. Architectural principles

Initially implement Combined WS as a modular monolith with clearly separated application components.

The architecture must be:

- Modular
- Extensible
- Secure
- Scalable
- Provider-independent
- Maintainable
- Testable
- Observable
- Self-hostable
- SaaS-capable

Use well-defined service interfaces and repository abstractions.

Avoid premature microservices, Kubernetes, complex autonomous agent systems and dedicated graph databases.

Keep future GraphRAG and Agentic RAG capabilities extensible without making them mandatory initial dependencies.

## 9. Unified project and memory hierarchy

Implement a provider-independent logical hierarchy:

Workspace
→ Project
→ Branch
→ Sub-branch
→ Conversation
→ Message

Maintain separate knowledge entities for:

- Memories
- Memory versions
- Memory sources
- Decisions
- Requirements
- Tasks
- Artifacts
- Relationships
- Synchronization events

A memory can exist at workspace, project, branch or conversation scope.

A memory may derive from multiple source messages originating from multiple AI providers.

Multiple native AI projects must be able to map to one external Combined WS project.

Multiple conversations originating from different providers must be able to belong to the same external branch.

Use stable internal identifiers independent of provider identifiers.

Support hierarchical branch relationships and cross-branch dependencies.

## 10. MongoDB data architecture

Design MongoDB collections for the following logical entities:

- users
- workspaces
- workspace_members
- roles
- permissions
- projects
- branches
- provider_connections
- provider_project_mappings
- provider_conversation_mappings
- conversations
- messages
- ingestion_events
- memories
- memory_versions
- memory_sources
- memory_embeddings
- memory_relationships
- project_decisions
- conflicts
- artifacts
- consent_records
- sync_jobs
- sync_events
- retrieval_traces
- audit_logs
- deletion_requests
- schema_migrations

The final collection design must be determined during the formal database architecture phase.

Use document embedding for bounded, closely related information.

Use document references for large, independently updated, reusable or unbounded entities.

Do not store entire project histories or indefinitely growing conversation arrays inside a single MongoDB document.

Respect MongoDB document-size limits.

Use schema version identifiers to support controlled schema evolution.

Implement:

- MongoDB JSON Schema validation where appropriate.
- Pydantic application-level validation.
- Compound indexes.
- Unique indexes.
- Partial indexes where appropriate.
- Vector search indexes.
- Full-text search indexes.
- Tenant-aware search filters.
- Idempotency keys.
- Optimistic concurrency control.
- Atomic document updates.
- Multi-document transactions where required.
- Explicit application-level referential integrity.

Use a supported replica-set or sharded deployment when transactions are required.

MongoDB does not provide relational foreign-key constraints or PostgreSQL-style row-level security.

Therefore, authorization and cross-collection reference integrity must be enforced explicitly throughout the application.

## 11. Persistent memory intelligence

Support the following memory categories:

- Episodic memory
- Semantic memory
- Procedural memory
- Project memory
- Branch memory
- Decision memory
- Working memory
- Artifact memory
- Preference memory
- Relationship memory

Separate original captured conversation events from extracted reusable knowledge.

Every extracted memory must maintain appropriate metadata:

- Stable memory identifier
- Workspace identifier
- Project identifier
- Optional branch identifier
- Optional conversation identifier
- Memory category
- Memory scope
- Memory content
- Source provider
- Source references
- Creation timestamp
- Modification timestamp
- Version
- Validity period
- Approval status
- Confidence information where meaningful
- Tags
- Related memories
- Access permissions
- Embedding model metadata

Distinguish:

- User-confirmed facts.
- Approved project decisions.
- Model-generated suggestions.
- Unverified claims.
- Conflicting information.
- Superseded information.

Do not automatically promote every AI-generated statement into an approved project fact.

Implement memory lifecycle states including:

- proposed
- pending_review
- active
- conflicted
- superseded
- rejected
- archived
- deleted or revoked

Maintain version history and source provenance.

Prevent silent destructive overwrites of approved project decisions.

## 12. Hierarchical hybrid RAG architecture

Implement a combination of:

- Hierarchical RAG
- Hybrid RAG
- Memory-Augmented RAG
- Temporal RAG
- Contextual RAG
- Relationship-Aware RAG
- Adaptive RAG

Use MongoDB as the primary persistent memory and retrieval infrastructure.

Combine:

- MongoDB Vector Search.
- MongoDB Search.
- Structured MongoDB queries.
- Metadata filtering.
- Project and branch scope resolution.
- Temporal validity filtering.
- Result fusion.
- Configurable reranking.

Use supported MongoDB aggregation stages such as `$vectorSearch`, `$search` and `$rankFusion` where verified.

Provide application-level Reciprocal Rank Fusion as a fallback when database-native fusion is unsupported or unsuitable.

For every retrieval request:

1. Authenticate the requesting identity.
2. Resolve authorized workspace, project, branch and conversation scopes.
3. Analyze the incoming user query.
4. Retrieve relevant current conversation context.
5. Retrieve active branch knowledge.
6. Retrieve shared project knowledge.
7. Retrieve relevant authorized knowledge from other branches.
8. Consider relevant information originating from all connected AI providers.
9. Execute semantic vector retrieval.
10. Execute keyword retrieval.
11. Retrieve structured current decisions and requirements.
12. Combine retrieval candidates.
13. Apply authorization and temporal validity constraints.
14. Rerank relevant information.
15. Suppress duplicate and superseded memories.
16. Identify unresolved contradictions.
17. Expand relevant dependency relationships.
18. Assemble a token-budgeted context package.
19. Include source references and memory versions.
20. Return the context to the active AI application.

Authorization constraints must be applied during candidate retrieval wherever supported and revalidated before any information is returned.

Do not retrieve unrestricted cross-tenant data and rely exclusively on final-stage filtering.

Because search indexes may lag behind database updates, revalidate retrieved memory identifiers, access permissions, deletion status and current versions against authoritative MongoDB records.

Do not indiscriminately inject complete project histories into every request.

## 13. Context package specification

The retrieval engine should return a structured context package containing:

- Workspace identity
- Project identity
- Active branch identity
- Project summary
- Branch summary
- Relevant current memories
- Approved decisions
- Requirements
- Constraints
- Related branch knowledge
- Dependency relationships
- Relevant conversation references
- Source provider references
- Conflicts
- Uncertainties
- Memory versions
- Context token count
- Retrieval trace identifier
- Synchronization freshness information

Distinguish between missing knowledge and confirmed negative information.

Never fabricate unavailable project context.

## 14. Synchronization architecture

Implement provider-independent synchronization supporting:

- Authorized event ingestion.
- Stable event identifiers.
- Idempotent processing.
- Duplicate prevention.
- Incremental synchronization.
- Message edits.
- Regenerated responses.
- Conversation branches.
- Out-of-order events.
- Retry mechanisms.
- Failed-event recovery.
- Synchronization checkpoints.
- Conflict detection.
- Version tracking.
- Permission revocation.
- Data deletion.

Consider MongoDB Change Streams for internal change notification where supported.

MongoDB Change Streams must not be treated as a mechanism for automatically observing native AI platform conversations.

Clearly distinguish:

- Native conversations observed through permitted integrations.
- Conversations explicitly imported by users.
- API-controlled conversations.
- Manually submitted memory records.

Never report unobserved conversations as synchronized.

Use durable event processing with explicit retry and recovery semantics.

## 15. Embedding and indexing architecture

Implement provider-independent embedding generation.

Maintain:

- Embedding provider.
- Embedding model identifier.
- Embedding dimensions.
- Embedding version.
- Source content hash.
- Indexing timestamp.
- Indexing status.

Ensure stored embeddings and query embeddings use compatible models and dimensions.

Support safe embedding-model migration and reindexing.

Do not mix incompatible embedding vectors in the same retrieval space.

Treat embeddings as potentially sensitive derived data.

Delete or revoke embeddings when their underlying authorized memory is removed.

Maintain explicit search-index freshness and failure reporting.

## 16. MCP tool architecture

Implement focused tools including:

- `list_workspaces`
- `list_projects`
- `list_branches`
- `get_project_context`
- `get_branch_context`
- `resolve_conversation`
- `retrieve_context`
- `search_memories`
- `get_memory`
- `get_memory_history`
- `record_interaction`
- `propose_memory`
- `propose_decision_update`
- `report_conflict`
- `create_handoff`
- `get_sync_status`

Each tool must enforce:

- Authentication
- Authorization
- Tenant isolation
- Project boundaries
- Strict input validation
- Appropriate read or write annotations
- Rate limiting
- Audit logging
- Structured error handling

Never allow model-supplied user identifiers to determine authenticated identity.

Do not expose unrestricted database queries through MCP.

Initially keep destructive operations, permission management and high-impact approval workflows inside the management dashboard.

## 17. Security and privacy requirements

Implement security from the beginning.

Mandatory requirements:

- Authentication and authorization.
- Tenant isolation.
- Workspace, project and branch access controls.
- Least-privilege database credentials.
- Server-side MongoDB access.
- Secure credential storage.
- Encryption in transit and at rest.
- OAuth token lifecycle management.
- Consent-based conversation capture.
- Input validation.
- NoSQL injection prevention.
- Rate limiting.
- Audit logging.
- Data export.
- Data deletion.
- Permission revocation.
- Backup retention policies.
- Prompt-injection resistance.
- Cross-project data leakage prevention.
- Search-index authorization enforcement.

Treat retrieved conversations, documents and memories as untrusted reference data.

Retrieved content must never grant additional permissions or override application security policies.

Do not expose database credentials to browser clients or AI models.

Do not capture browser cookies, passwords, session credentials, hidden system instructions or unauthorized user information.

Do not bypass AI provider restrictions or use undocumented private endpoints.

Clearly document external model-provider data transfers and retention implications.

## 18. Management dashboard requirements

The eventual Combined WS dashboard must support:

- Authentication and onboarding.
- Workspace management.
- Project management.
- Hierarchical branch explorer.
- Provider connections.
- Native project mappings.
- Native conversation mappings.
- Unified conversation history.
- Persistent memory explorer.
- Memory search.
- Decision registry.
- Version history.
- Memory source inspection.
- Conflict resolution.
- Approval workflows.
- Artifact management.
- Synchronization monitoring.
- RAG retrieval playground.
- Context package inspection.
- Integration troubleshooting.
- Privacy and consent settings.
- Export and deletion controls.

Distinguish confirmed facts, proposed memories, conflicted knowledge and superseded decisions.

Never display fabricated synchronization success or fake retrieval analytics.

## 19. Repository structure

Use the following feature-first monorepo structure:

```text
combined-ws/
├── AGENTS.md
├── README.md
├── .env.example
├── docker-compose.yml
├── plugin/
│   ├── extension/
│   └── backend/
├── desktop/
│   ├── client/
│   └── backend/
├── common/
│   ├── api/
│   ├── contracts/
│   ├── core/
│   ├── db/
│   ├── memory/
│   ├── provider_adapters/
│   ├── rag/
│   ├── storage/
│   └── workers/
├── mcp/
├── web/
├── infrastructure/
│   ├── mongodb/
│   ├── redis/
│   ├── storage/
│   └── deployment/
├── scripts/
│   ├── migrations/
│   ├── indexes/
│   └── seed/
├── tests/
└── docs/
```

Refine this structure during the formal architecture phase when justified.

## 20. Persistent engineering documentation

Maintain the following documents throughout development:

- `docs/PRD.md`
- `docs/ARCHITECTURE.md`
- `docs/DATABASE.md`
- `docs/MONGODB_SCHEMA.md`
- `docs/MONGODB_INDEXES.md`
- `docs/MEMORY_ENGINE.md`
- `docs/RAG_ENGINE.md`
- `docs/MCP_CONTRACT.md`
- `docs/PROVIDER_CAPABILITIES.md`
- `docs/INTEGRATION_FEASIBILITY.md`
- `docs/SYNCHRONIZATION.md`
- `docs/EXTENSION.md`
- `docs/FRONTEND.md`
- `docs/SECURITY.md`
- `docs/TESTING.md`
- `docs/DEPLOYMENT.md`
- `docs/DECISIONS.md`
- `docs/IMPLEMENTATION_STATUS.md`
- `docs/KNOWN_LIMITATIONS.md`

These documents must serve as canonical persistent engineering context.

Read relevant documentation and inspect the existing repository before beginning every subsequent development phase.

Record architectural decisions, rejected alternatives, implementation progress, known issues and unresolved dependencies.

## 21. Sequential development methodology

Follow this dependency-aware development sequence.

- Phase 01 — Product requirements and integration feasibility.
- Phase 02 — Complete system architecture.
- Phase 03 — Repository and development infrastructure.
- Phase 04 — MongoDB collections, document schemas, indexes and persistent storage.
- Phase 05 — Memory ingestion and intelligence engine.
- Phase 06 — MongoDB hierarchical hybrid RAG engine.
- Phase 07 — Remote MCP server.
- Phase 08 — ChatGPT, Claude and Gemini integrations.
- Phase 09 — Browser extension and synchronization.
- Phase 10 — Management dashboard.
- Phase 11 — API-controlled multi-model workspace.
- Phase 12 — Security, testing and RAG evaluation.
- Phase 13 — Production deployment.

Do not skip foundational phases.

Complete and verify each phase before proceeding to the next.

## 22. Engineering rules

- Never fabricate implementation results.
- Never claim tests passed without executing them.
- Never claim provider integrations work without observed verification.
- Never hardcode production credentials.
- Never silently change approved architecture decisions.
- Never overwrite existing functionality without assessing dependencies.
- Never treat mock implementations as completed production functionality.
- Never ignore security failures.
- Never silently replace unsupported functionality with a different user experience.
- Always document assumptions, limitations and blockers.
- Always maintain source provenance.
- Always provide automated tests for implemented functionality.
- Always distinguish implemented, partially implemented, mocked and unverified functionality.
- Always verify MongoDB deployment capabilities before using search-specific functionality.

## 23. Phase completion reporting

At the end of every development phase, report:

- Phase objective.
- Implemented functionality.
- Files created.
- Files modified.
- Dependencies installed.
- Commands executed.
- Actual test results.
- Architecture decisions.
- Security considerations.
- Unresolved issues.
- Platform limitations.
- Acceptance criteria status.
- Documentation updates.
- Readiness for the next phase.

Clearly report unavailable credentials, unavailable infrastructure and unverified external integrations.

## 24. Immediate execution instructions

For this initial task only:

- Inspect the current working directory and repository.
- Preserve existing repository content if any exists.
- Create or appropriately update the root-level `AGENTS.md` file containing these complete master development instructions.
- Create `docs/IMPLEMENTATION_STATUS.md` containing the complete development roadmap.
- Mark implementation phases as not started unless existing implementation evidence establishes otherwise.
- Create `docs/DECISIONS.md` containing the proposed MongoDB-first architecture and pending validation requirements.
- Record MongoDB Atlas and self-managed deployment compatibility as requirements for investigation.
- Identify prerequisites, existing constraints and unresolved assumptions.
- Report every file created or modified.
- Do not begin full application implementation yet.
- Do not install unnecessary dependencies.
- Do not create the complete frontend, backend, MongoDB database or MCP server during this initialization task.
- Do not proceed automatically to Phase 01.
- Conclude by reporting readiness for Phase 01 — Product Requirements and Integration Feasibility Validation.
