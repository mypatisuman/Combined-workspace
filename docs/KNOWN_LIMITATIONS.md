# Combined WS — Known Limitations & Platform Constraints

**Last Updated:** 2026-11-29  
**Phase:** Phase 01 — Product Requirements and Integration Feasibility  

---

## 1. Native AI Platform Limitations

1. **No Automatic Pre-Response or Post-Response Hooks (ChatGPT, Claude, Gemini):**
   - None of the three native consumer/team chat interfaces allow third-party services to register deterministic pre-response retrieval hooks or post-response persistence hooks.
   - **Impact:** Native models only call Combined WS MCP tools when prompted or when the model's planner chooses to invoke a tool.
   - **Mitigation:** Combine explicit user instructions/prompts with the Chromium MV3 browser extension (Layer 3) for consented capture & context insertion, and provide the optional API-controlled chat workspace (Layer 4) where deterministic hooks are guaranteed.

2. **No Access to Internal Provider Memory Databases or Hidden System Prompts:**
   - OpenAI Memory, Anthropic Memory/Project instructions, and Google Gemini saved info/Gems remain private to each vendor and are not readable or writable by external MCP servers.
   - **Mitigation:** Maintain Combined WS's unified external MongoDB memory hierarchy as the source of truth across providers.

3. **No Guaranteed Native Project or Conversation Identifiers in MCP Payloads:**
   - ChatGPT Projects, Claude Projects, and Gemini Gems do not automatically forward internal project IDs or guaranteed conversation IDs to remote MCP tool arguments.
   - **Mitigation:** Provide `resolve_conversation` and explicit project/branch selection in MCP prompts, the browser extension (reading visible tab URLs where present), and the management dashboard.

4. **Incomplete Native History & Export/Import Asymmetry:**
   - Account-wide exports (ChatGPT Data Export ZIP, Claude data export, Google Takeout / Workspace Data Export) are asynchronous and not per-project; native interfaces do not support programmatically re-importing full live threads into third-party chats.
   - **Mitigation:** Support importing official export archives as `explicit_import` records, browser capture of visible threads, and explicit MCP/handoff summaries (`create_handoff`).

5. **Mobile & Native Desktop App Gaps:**
   - Browser extensions (Layer 3) run only in Chromium desktop browsers and cannot run inside ChatGPT/Claude/Gemini iOS/Android or native desktop apps.
   - **Mitigation:** Remote MCP connectors (Layer 1/2) work across supported mobile/desktop surfaces where the vendor supports synced connectors (e.g., Claude Mobile/Desktop, Gemini Android/iOS), supplemented by Combined WS's mobile-friendly web dashboard.

6. **Legacy ChatGPT Plugins Retired:**
   - OpenAI's legacy `ai-plugin.json` plugin model is deprecated and shut down; integrations must target **MCP + Apps SDK** over Streamable HTTP / SSE with OAuth.

---

## 2. Browser Extension Limitations (Chromium MV3)

1. **DOM Fragility:** Provider web UIs (`chatgpt.com`, `claude.ai`, `gemini.google.com`) change markup without notice. Independent provider adapters must fail safely, never guess hidden fields, and never scrape private/undocumented endpoints.
2. **Strict Store Policies:** Chrome Web Store bans remotely hosted code (`eval`, remote `<script>`) and rejects broad `<all_urls>` host permissions. Users may also restrict host permissions to "On click" at runtime.
3. **Visible Content Only:** The extension can only observe conversation turns currently rendered in the active tab with user consent—never hidden history, cookies, or credentials.

---

## 3. Infrastructure and provider verification limits

1. Windows exposes a standalone MongoDB service. Ubuntu WSL provides Docker and Compose for the isolated development replica set. The Windows pnpm shim was unavailable in the managed shell, so frontend checks used installed package binaries and the Linux container build used Corepack and the pinned package manager.
2. Atlas Local development evidence applies to the isolated Compose topology. Managed Atlas and supported self-managed Search configurations still need independent qualification. [Database decision](DECISIONS.md#mongodb-deployment-compatibility)
3. Live native verification requires eligible signed-in ChatGPT, Claude, and Gemini accounts, an isolated test workspace, and a public HTTPS MCP endpoint. Direct provider API, extraction and embedding tests need separately configured model API credentials. [Account and surface requirements](PROVIDER_CAPABILITIES.md)
