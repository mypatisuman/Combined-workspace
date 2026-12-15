const { app, BrowserWindow, clipboard, dialog, ipcMain, safeStorage, shell } = require("electron");
const path = require("node:path");
const fs = require("node:fs/promises");
const { pathToFileURL } = require("node:url");
const { createSharedMemoryConnections } = require("./shared-memory-connection.cjs");

const page = path.join(__dirname, "index.html");
const apiBase = "http://127.0.0.1:8000/api/v1";
const sharedConnections = createSharedMemoryConnections({
  directory: () => app.getPath("userData"),
  storage: safeStorage,
  canPersist: () => process.platform !== "linux" ||
    /^(kwallet[56]?|gnome_libsecret)$/.test(safeStorage.getSelectedStorageBackend?.() ?? ""),
});
const providerSites = new Map([
  ["chatgpt", "https://chatgpt.com/"],
  ["claude", "https://claude.ai/"],
  ["gemini", "https://gemini.google.com/"],
]);
const chatPaths = new Map([
  ["chatgpt", /^\/(?:c|g)\/[^/]+(?:\/[^/]+)*\/?$/],
  ["claude", /^\/(?:chat|project)\/[^/]+\/?$/],
  ["gemini", /^\/app\/[^/]+\/?$/],
]);


function verifySender(event) {
  if (event.senderFrame?.url !== pathToFileURL(page).href) {
    throw new Error("Unexpected workspace request origin.");
  }
}

const resourceId = (id) => typeof id === "string" && /^[a-zA-Z0-9_-]{1,100}$/.test(id);

function bearerOptions(token) {
  if (typeof token !== "string" || !/^[A-Za-z0-9_.-]{1,4096}$/.test(token)) {
    throw new Error("Connect with a valid Combined WS access token.");
  }
  return { headers: { Authorization: `Bearer ${token}` }, redirect: "error" };
}

function projectRequest(workspace, project, token) {
  if (![workspace, project].every(resourceId)) {
    throw new Error("Choose a shared workspace and project.");
  }
  return {
    url: `${apiBase}/workspaces/${workspace}/projects/${project}`,
    options: bearerOptions(token),
  };
}

function artifactRequest(workspace, project, token) {
  const { url, options } = projectRequest(workspace, project, token);
  return { url: `${url}/artifacts`, options };
}

async function sharedMemoryRequest(url, options) {
  let response;
  try {
    response = await fetch(url, { ...options, signal: AbortSignal.timeout(35000) });
  } catch (error) {
    const reason = error.name === "TimeoutError" ? "The local API took too long to respond." :
      "The local API is unavailable. Start Combined WS API and try again.";
    throw new Error(reason);
  }
  if (!response.ok) {
    const error = await response.json().catch(() => null);
    const detail = typeof error?.detail === "string" ? ` ${error.detail.slice(0, 240)}` : "";
    const failure = new Error(`Shared memory request failed (HTTP ${response.status}).${detail}`);
    failure.status = response.status;
    throw failure;
  }
  return response.json();
}

async function branchPost(link, token, endpoint, body) {
  if (endpoint && !resourceId(link?.branch)) throw new Error("Choose a parent branch.");
  const { url, options } = projectRequest(link?.workspace, link?.project, token);
  const target = `${url}/branches${endpoint ? `/${link.branch}/${endpoint}` : ""}`;
  return sharedMemoryRequest(target, {
    ...options, method: "POST",
    headers: { ...options.headers, "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

async function withChatConnection(localId, request) {
  const token = await sharedConnections.get(localId);
  if (!token) throw new Error("Connect shared memory for this project to continue.");
  try {
    return await request(token);
  } catch (error) {
    if (error.status !== 401) throw error;
    await sharedConnections.remove(localId, token);
    throw new Error("The shared memory connection expired. Reconnect to continue.");
  }
}

function chatTargets(token, workspace, project) {
  const target = new URL(`${apiBase}/desktop/chat-targets`);
  if (workspace) {
    if (!resourceId(workspace)) throw new Error("Choose a shared workspace.");
    target.searchParams.set("workspace", workspace);
  }
  if (project) {
    if (!workspace || !resourceId(project)) throw new Error("Choose a shared project.");
    target.searchParams.set("project", project);
  }
  return sharedMemoryRequest(target, bearerOptions(token));
}

ipcMain.handle("workspace:memory-connection-status", async (event, localId) => {
  verifySender(event);
  return Boolean(await sharedConnections.get(localId));
});

ipcMain.handle("workspace:connect-memory", async (event, localId, token, link) => {
  verifySender(event);
  if (!resourceId(localId)) throw new Error("Choose a desktop project.");
  await chatTargets(token, link?.workspace, link?.project);
  return { persisted: await sharedConnections.save(localId, token) };
});

ipcMain.handle("workspace:disconnect-memory", (event, localId) => {
  verifySender(event);
  return sharedConnections.remove(localId);
});

ipcMain.handle("workspace:chat-targets", (event, localId, workspace, project) => {
  verifySender(event);
  return withChatConnection(localId, (token) => chatTargets(token, workspace, project));
});

ipcMain.handle("workspace:create-chat-parent", (event, localId, link, name, requestId) => {
  verifySender(event);
  if (typeof name !== "string" || !name.trim() || name.length > 120 || !resourceId(requestId)) {
    throw new Error("Enter a valid branch name.");
  }
  return withChatConnection(localId, (token) => branchPost(link, token, "", { name, request_id: requestId }));
});

ipcMain.handle("workspace:new-chat-instance", (event, localId, parent, name, requestId, handoffId) => {
  verifySender(event);
  if (typeof name !== "string" || !name.trim() || name.length > 120 || !resourceId(requestId)) {
    throw new Error("Enter a chat name.");
  }
  if (handoffId != null && !resourceId(handoffId)) throw new Error("Choose a valid handoff.");
  return withChatConnection(localId, (token) => branchPost(parent, token, "new-chat", {
    name, request_id: requestId, handoff_id: handoffId ?? null,
    parent_conversation_id: handoffId && resourceId(parent?.conversation) ? parent.conversation : null,
  }));
});

ipcMain.handle("workspace:handoff", (event, localId, link, operation, body) => {
  verifySender(event);
  const endpoints = new Map([
    ["save", "handoffs"], ["review", "handoffs/review"],
    ["drafts", "handoffs/drafts"], ["resume", "handoffs/resume"],
  ]);
  const endpoint = endpoints.get(operation);
  if (!endpoint || !body || typeof body !== "object" || Array.isArray(body) || JSON.stringify(body).length > 16000) {
    throw new Error("Choose a valid handoff action.");
  }
  return withChatConnection(localId, (token) => branchPost(link, token, endpoint, body));
});

ipcMain.handle("workspace:answer-from-memory", (event, localId, link, query) => {
  verifySender(event);
  if (typeof query !== "string" || !query.trim() || query.length > 2000) {
    throw new Error("Enter a question of up to 2,000 characters.");
  }
  return withChatConnection(localId, (token) => branchPost(link, token, "answer-from-memory", { query }));
});

ipcMain.handle("workspace:chat-memory", async (event, localId, link, query, requestId) => {
  verifySender(event);
  if (!resourceId(link?.conversation) || typeof query !== "string" || !query.trim() ||
      query.length > 2000 || !resourceId(requestId)) throw new Error("Enter a valid memory query.");
  const result = await withChatConnection(localId, (token) => branchPost(link, token, "agent-runs", {
    request_id: requestId, query, conversation_id: link.conversation, context_tokens: 2200,
  }));
  const context = result.contexts?.[0];
  if (!context || result.run?.status !== "completed") throw new Error("Shared memory retrieval did not complete.");
  const entries = [
    ...(context.approved_decisions ?? []).map((item) => ({
      decision: item.decision_id, version: item.version, source: item.source_provider,
      title: item.title, content: item.statement,
    })),
    ...[context.relevant_memories, context.requirements, context.constraints, context.related_branch_knowledge]
      .flatMap((items) => items ?? []).map((item) => ({
        memory: item.memory_id, version: item.version, source: item.source_provider,
        title: item.title, content: item.content,
      })),
  ];
  let reference = "";
  for (const entry of entries) {
    const line = JSON.stringify(entry);
    if (reference.length + line.length + 1 <= 12000) reference += `${line}\n`;
  }
  return reference.trimEnd();
});

ipcMain.handle("workspace:link-file-project", async (event, localId, name, token) => {
  verifySender(event);
  const { options } = artifactRequest("desktop", "desktop", token);
  const response = await fetch("http://127.0.0.1:8000/api/v1/desktop/project-link", {
    ...options, method: "POST", signal: AbortSignal.timeout(15000),
    headers: { ...options.headers, "Content-Type": "application/json" },
    body: JSON.stringify({ local_id: localId, name }),
  });
  if (!response.ok) throw new Error(`Could not link the desktop project (HTTP ${response.status}).`);
  return response.json();
});

ipcMain.handle("workspace:list-files", async (event, workspace, project, token) => {
  verifySender(event);
  const { url, options } = artifactRequest(workspace, project, token);
  const response = await fetch(url, { ...options, signal: AbortSignal.timeout(15000) });
  if (!response.ok) throw new Error(`File list failed (HTTP ${response.status}).`);
  return response.json();
});

ipcMain.handle("workspace:download-file", async (event, workspace, project, token, id, name) => {
  verifySender(event);
  const { url, options } = artifactRequest(workspace, project, token);
  if (typeof id !== "string" || !/^[a-zA-Z0-9_-]{1,100}$/.test(id) ||
      typeof name !== "string" || path.basename(name) !== name || [".", ".."].includes(name)) {
    throw new Error("Invalid file selection.");
  }
  const { filePath } = await dialog.showSaveDialog(BrowserWindow.fromWebContents(event.sender), {
    defaultPath: name,
  });
  if (!filePath) return false;
  const response = await fetch(`${url}/${id}`, { ...options, signal: AbortSignal.timeout(60000) });
  if (!response.ok) throw new Error(`Download failed (HTTP ${response.status}).`);
  await fs.writeFile(filePath, Buffer.from(await response.arrayBuffer()));
  return true;
});

ipcMain.handle("workspace:upload-files", async (event, workspace, project, token) => {
  verifySender(event);
  const { url, options } = artifactRequest(workspace, project, token);
  const { filePaths } = await dialog.showOpenDialog(BrowserWindow.fromWebContents(event.sender), {
    properties: ["openFile", "multiSelections"],
  });
  const results = [];
  const limit = 20 * 1024 * 1024;
  for (const filePath of filePaths) {
    const filename = path.basename(filePath);
    try {
      const file = await fs.open(filePath, "r");
      let body;
      try {
        const stat = await file.stat();
        if (!stat.isFile() || stat.size > limit) throw new Error("Choose a file up to 20 MiB.");
        const buffer = Buffer.alloc(stat.size + 1);
        const { bytesRead } = await file.read({ buffer, position: 0 });
        if (bytesRead !== stat.size) throw new Error("The file changed while reading. Try again.");
        body = buffer.subarray(0, bytesRead);
      } finally {
        await file.close();
      }
      const target = new URL(url);
      target.searchParams.set("filename", filename);
      const response = await fetch(target, {
        ...options, method: "POST", body, signal: AbortSignal.timeout(60000),
      });
      if (!response.ok) throw new Error(`Upload failed (HTTP ${response.status}).`);
      results.push({ filename });
    } catch (error) {
      results.push({ filename, error: error.message });
    }
  }
  return results;
});

ipcMain.handle("workspace:pick-folder", async (event) => {
  verifySender(event);
  const window = BrowserWindow.fromWebContents(event.sender);
  const result = await dialog.showOpenDialog(window, { properties: ["openDirectory"] });
  return result.canceled ? null : result.filePaths[0];
});

ipcMain.handle("workspace:check-api", async (event) => {
  verifySender(event);
  try {
    const response = await fetch("http://127.0.0.1:8000/healthz", {
      signal: AbortSignal.timeout(2500),
      redirect: "error",
    });
    const body = await response.json();
    return response.ok && body.status === "ok" ? "available" : "unhealthy";
  } catch {
    return "unavailable";
  }
});

function validateChatLink(providerId, value) {
  const home = providerSites.get(providerId);
  if (typeof value !== "string" || value.length > 2048 || !home) return null;
  try {
    const url = new URL(value);
    if (url.origin !== new URL(home).origin || url.username || url.password) return null;
    if (!chatPaths.get(providerId).test(url.pathname)) return null;
    return url.origin + url.pathname;
  } catch {
    return null;
  }
}

ipcMain.handle("workspace:validate-chat", (event, providerId, value) => {
  verifySender(event);
  return validateChatLink(providerId, value);
});

ipcMain.handle("workspace:copy-draft", (event, value) => {
  verifySender(event);
  if (typeof value !== "string" || value.length > 20000) throw new Error("Invalid draft.");
  clipboard.writeText(value);
});

ipcMain.handle("workspace:open-provider", async (event, providerId, link) => {
  verifySender(event);
  const url = link == null ? providerSites.get(providerId) : validateChatLink(providerId, link);
  if (!url) throw new Error("Invalid web chat address.");
  await shell.openExternal(url);
});

const { createProviderApi } = require("./provider-api.cjs");
const providerApi = createProviderApi();

for (const method of ["status", "connect", "remove", "send"]) {
  ipcMain.handle(`workspace:api-${method}`, async (event, ...args) => {
    verifySender(event);
    try {
      return await providerApi[method](...args);
    } catch {
      return { error: "The provider operation could not be completed." };
    }
  });
}

function createWindow() {
  const window = new BrowserWindow({
    title: "Combined WS",
    width: 1390,
    height: 860,
    minWidth: 780,
    minHeight: 620,
    backgroundColor: "#f8f8fa",
    autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, "preload.cjs"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  window.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  window.webContents.on("will-navigate", (event) => event.preventDefault());
  window.webContents.session.setPermissionRequestHandler((_contents, _permission, callback) => callback(false));
  return window;
}

app.whenReady().then(async () => {
  const window = createWindow();
  await window.loadFile(page);
  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) void createWindow().loadFile(page);
  });
}).catch((error) => {
  console.error(error);
  app.exit(1);
});

app.on("window-all-closed", () => {
  if (process.platform !== "darwin") app.quit();
});
