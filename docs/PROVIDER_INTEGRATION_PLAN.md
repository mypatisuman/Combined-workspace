# Combined WS delivery plan

## Phase 08 in progress

For a private single-account connector test, configure an active MongoDB Combined WS user in `OAUTH_ACCOUNT_USER_ID` and generate the dedicated password verifier with `python scripts/connector_password.py`. Put the generated `OAUTH_ACCOUNT_PASSWORD_HASH` in the backend environment. Set `OAUTH_ISSUER_URL` to the externally reachable HTTPS origin and `MCP_PUBLIC_DOMAIN` to its hostname. Use a strong deployment signing secret and one API worker for this pilot. Add the HTTPS `/mcp` endpoint to the provider and approve using the dedicated Combined WS connector password.

The account-backed flow is opt-in. Without it, the demo authorization form remains local-only and remote authorization returns HTTP 503. Durable OAuth state and multi-user authentication are still pending. Connector registrations and refresh tokens can be lost when the API restarts.

### Isolated connector pilot

The pilot launcher uses the existing MCP implementation and a separate local MongoDB database seeded with sample data. It binds to `127.0.0.1:8128` and limits ingress to OAuth, MCP, and liveness. It uses Dynamic Client Registration and public clients with PKCE S256. Choose **OAuth** and **Dynamic Client Registration** wherever the provider exposes those choices. The pilot verifies callback URLs for ChatGPT, Claude, and Gemini and publishes discovery metadata using the configured external origin. The app's regular `.env` remains the source of the loopback MongoDB connection only.

From the repository root in PowerShell, initialize the pilot and run it on loopback for development.

```powershell
.\.venv\Scripts\python.exe -m scripts.connector_pilot init
.\.venv\Scripts\python.exe -m scripts.connector_pilot run
```

In a second terminal, run the preflight and retrieve the dedicated consent password when you are ready to connect. The password command displays it only in your terminal.

```powershell
.\.venv\Scripts\python.exe -m scripts.connector_pilot verify
.\.venv\Scripts\python.exe -m scripts.connector_pilot show-password
```

For provider testing, point a trusted TLS reverse proxy or HTTPS tunnel at port `8128`. Forward the public `Host` and the trusted `X-Forwarded-Proto` value from the TLS edge. Run the pilot and preflight with `--origin https://your-pilot-host` in separate terminals. Copy the resulting `https://your-pilot-host/mcp` URL into each provider and approve with the dedicated password at the same origin. You can open the pilot's root URL in a browser for setup instructions. Opening `/mcp` directly in a browser also displays those instructions. MCP clients receive the OAuth challenge when they call `/mcp` without a token. The preflight exercises HTTPS discovery, consent, PKCE, MCP tool listing, sample-memory retrieval, token refresh, and revocation. A transient tunnel hostname can rotate. Restart the pilot with the new origin and reconnect providers when that happens.

### Fixed HTTPS hostname for provider connections

A gateway response of `502 no tunnel` for both `/mcp` and `/favicon.ico` means the temporary tunnel is gone. Use an account-owned hostname for repeated connector testing. Install or extract the [official ngrok CLI](https://ngrok.com/download/windows), then start the isolated pilot and tunnel together from the repository root.

```powershell
.\.venv\Scripts\python.exe -m scripts.connector_pilot_ngrok
```

Enter the ngrok agent authtoken in the hidden terminal prompt or press Enter to use the agent's existing local configuration. The launcher finds ngrok on `PATH` or in the standard extracted folder under Windows Downloads. It discovers the account's [assigned dev domain](https://ngrok.com/docs/gateway/domains#dev-domains) via the local ngrok API on port `4040`. Use `--ngrok` for a different binary location or `--origin` to specify the HTTPS origin directly. The launcher uses loopback port `8129`, disables ngrok request inspection, and checks public pilot health and OAuth metadata before printing the connector URL. Keep that terminal open while testing. The hostname stays the same when you restart the agent. Restarting the Combined WS pilot can require OAuth registration again because its registrations and tokens are in process memory. If ngrok displays a browser confirmation before the pilot consent page, select **Visit** to continue.

If an approval failed before a pilot restart, open a fresh sign-in from the provider's connector settings using the same MCP URL. The consent page uses `Referrer-Policy: same-origin` so browsers preserve the pilot's origin on form submissions and withhold referrer details from external callbacks. The preflight checks that the server rejects both `null` and unrelated origins.

When testing a provider, first ask it to list Combined WS workspaces, then retrieve the database decision and its source from the **Software Development** sample project. Use the standard provider menus below. No directory publication is needed for this private test.

| Provider | Configuration to verify | Status |
| --- | --- | --- |
| ChatGPT | Add a custom MCP server from ChatGPT Plugins. Verify the OAuth discovery and registration mode selected for the connection, tool OAuth metadata, and write confirmation in the eligible workspace. | Official path documented. Live handshake pending. |
| Claude | Add the HTTPS MCP endpoint as a custom connector and use Connect to authenticate. Verify account and workspace controls, OAuth, and tool calls from Anthropic infrastructure. | Official path documented. Live handshake pending. |
| Gemini | Use Custom apps under Connected Apps on an eligible account, or Gemini Apps Developer Mode for testing. Choose Dynamic Client Registration and verify OAuth discovery and tool execution. | Official path documented. Live handshake pending. |

Use explicit workspace, project, and branch selection where a native identifier is unavailable. Preserve the provider capability matrix and document observed differences by account and surface.

### Integration acceptance

1. Deploy an HTTPS test endpoint against isolated test data. Confirm account-bound consent, read and write scopes, token refresh and revocation, and denied cross-workspace access.
2. In each eligible native product, connect, discover tools, retrieve a seeded memory with provenance, and verify source and version. Exercise a consented write and confirm it enters the proposal workflow.
3. Approve a memory sourced from one provider, retrieve it from another alongside a requirement sourced from a third, then supersede it and verify current and historical views. Record outcomes and any provider-specific fallback before closing Phase 08.

## Workflow handoff pilot

Start the isolated pilot with the optional Electron listener from an interactive PowerShell terminal. Leave port 8000 free for this listener.

```powershell
.\.venv\Scripts\python.exe -m combined_ws_mcp.connector_pilot_ngrok --desktop
```

In a second terminal, run `pnpm desktop`. The public MCP endpoint and Electron’s loopback-only API use the same isolated MongoDB database and signing service. The pilot terminal displays a short-lived access token for Electron’s existing shared-memory connection. Enter it once per project connection. Keep the token in your local terminal and Electron. Use the pilot consent password for the native provider connections.

1. Connect ChatGPT and Claude to the pilot's HTTPS MCP URL using eligible accounts. In ChatGPT, ask Combined WS to save a workflow handoff in **Software Development** on the **Architecture** branch with Claude as the destination. Use a specific approved topic such as the primary MongoDB database, and include a next action. The tool saves a draft.
2. In Electron, use **Handoffs → Link current branch** and select the same shared project and Architecture branch. Then select **Review draft**, check the citations, and select **Mark ready**.
3. In Claude, ask Combined WS to resume the ready handoff in the same project and branch. Confirm that the next action and versioned evidence are visible. If the provider does not select the tool, use the Chromium companion’s **Find ready handoff**, review the evidence, and insert it into the empty composer.
4. In Electron, open **Handoffs → Find ready handoff → Start fresh chat**. The transcript opens empty. Ask a follow-up in Combined WS chat to load the handoff and its citations.
5. Supersede or revoke a linked evidence source. Confirm that resume asks for review and withholds the old work notes. Revise the handoff, review the current sources, and mark the new revision ready.

For a regular API deployment, apply database migration `0012` through the development migration runner. The isolated pilot prepares its own handoff collection on startup. Account onboarding, native write confirmation, and live ChatGPT and Claude acceptance are separate pilot checks.

## Remaining phases

| Phase | Deliverable | Release gate |
| --- | --- | --- |
| 09 | Chromium capture and context insertion, native mappings, live extraction and embedding dispatch, retries and recovery | Opt-in visible capture, consent revocation, idempotency, retry, and real MongoDB search verified |
| 10 | Account and workspace management UI, branch explorer, memory/decision review, artifact and sync views, privacy controls | Dashboard workflows and tenant isolation verified end to end |
| 11 | OpenAI, Anthropic, and Gemini API chat with model switching and opt-in comparison | Retrieval precedes generation and authorized persistence survives model switches |
| 12 | Security and retrieval evaluation | Access control, prompt injection, deletion, and retrieval quality evaluated with realistic data and live infrastructure |
| 13 | Production deployment | Target MongoDB deployment, HTTPS, monitoring, backups and restore, and release smoke tests verified |

Phase 08 live verification requires eligible provider accounts, a test workspace and public HTTPS endpoint. Live storage and worker verification require a supported MongoDB deployment with Search and Vector Search, Redis, and credentials for the configured model and embedding providers. Use the phase gates in the implementation roadmap before moving to the next phase.

## Official integration references

- [ChatGPT custom MCP server](https://developers.openai.com/api/docs/guides/custom-mcp-server)
- [OpenAI plugin authentication](https://developers.openai.com/plugins/build/auth)
- [Claude custom connectors](https://support.claude.com/en/articles/11175166-get-started-with-custom-connectors-using-remote-mcp)
- [Gemini Developer Mode](https://developers.google.com/connected-apps/mcp/dev-mode)
- [Google Connected Apps MCP server guide](https://developers.google.com/connected-apps/mcp/)
