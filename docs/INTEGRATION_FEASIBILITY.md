# Combined WS integration feasibility

**Phase 01 review** 2026-12-13

**Decision** Proceed with the four-layer modular monolith. The first acceptance run uses ChatGPT to save a draft, Electron to approve the source-backed handoff, and Claude to resume it. Gemini remains a required integration with separate eligibility and acceptance. This decision qualifies the implementation approach. Production and signed-in integration acceptance remain open.

| Layer | Decision | Conditions and fallback |
| --- | --- | --- |
| Remote MCP | Proceed. Use the current FastAPI-mounted Streamable HTTP server and OAuth. Keep server-derived identity, scope, audit and Origin checks. | Test through publicly reachable HTTPS with synthetic data before native onboarding. The existing isolated pilot can qualify protocol behavior locally. |
| Native provider connections | Proceed conditionally per provider. Test ChatGPT custom MCP and Claude remote connector first. Use Gemini Connected Apps or its developer route on an eligible account. | Use workspace/project/branch selection by name when native IDs are unavailable. Ask for explicit tool invocation when automatic selection is unreliable. Use the browser companion or the controlled client when a native client or account is ineligible. Public directory submissions are separate. |
| Chromium companion | Proceed with explicit visible capture, preview and insertion using an active-tab grant. | If a supported DOM or visible conversation ID cannot be resolved, offer manual branch selection and explicit capture or import where permitted. Offline replay and real-page adapter compatibility remain acceptance work. |
| Direct model APIs | Proceed as an optional path for app-controlled ordering and provider switching. | Resolve authorization and retrieve context before the selected model call. Persist authorized turns under one logical conversation afterward. Explain API keys and billing separately from native subscriptions. Strict evidence-only operation remains available without model synthesis. |

## Native and data boundaries

Use Combined WS mappings as the source of project and branch scope. Opaque provider references can assist mapping when exposed through supported features. Keep uncaptured or unauthorized conversations absent from sync health. Treat observable UI content and retrieved context as untrusted data. Capture and provider transfers require authorized scope and consent as applicable. Keep approval of consequential decisions, permission changes, and deletion in Combined WS management surfaces.

## MongoDB feasibility

Atlas is the managed reference candidate. Atlas Local is the development candidate. MongoDB documents supported self-managed Search and Vector Search configurations using the search component, with edition and deployment-specific requirements. Qualify each chosen environment independently. Pin supported versions and prove scoped index filtering, readiness, approved-version reads, transactions and fallback behavior. Keep app-level fusion available when native fusion is absent. [MongoDB deployment options](https://www.mongodb.com/docs/vector-search/deployment/deployment-options/) · [Self-managed search](https://www.mongodb.com/docs/search/self-managed/current/) · [Pending database gates](DECISIONS.md#mongodb-deployment-compatibility)

## Evidence and next gates

- **AC-P01-01** Requirements and pilot priorities reviewed against the master instructions. [PRD](PRD.md)
- **AC-P01-02** Official provider, browser and protocol capabilities checked. The applicable plan, account role, geography and surface must be confirmed again for each live tester. [Provider matrix and official references](PROVIDER_CAPABILITIES.md)
- **AC-P01-03** Four feasibility decisions and fallback paths documented above.
- **AC-P01-04** The existing authenticated MCP/OAuth suite, including the workflow-handoff message path, ran in the local Python suite. The previous retired POC is superseded by the current MCP package and isolated pilot. [Pilot runbook](PROVIDER_INTEGRATION_PLAN.md)

For Phase 08, exercise discovery, an authorized read, a proposed write, confirmation when prompted, an approved handoff, revocation, and tenant isolation. Record results per provider before claiming support on that surface. Require eligible provider accounts, a stable HTTPS endpoint, and synthetic workspaces. Saved sources, decisions and approvals should be inspected before the handoff is eligible to resume. [Acceptance criteria](ACCEPTANCE_CRITERIA.md)
