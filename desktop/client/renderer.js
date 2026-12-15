const providers = {
  chatgpt: { name: "ChatGPT", company: "OpenAI", icon: "◉" },
  claude: { name: "Claude", company: "Anthropic", icon: "✳" },
  gemini: { name: "Gemini", company: "Google", icon: "✦" },
};
const storageKey = "combined-ws.desktop.v1";
const get = (id) => document.getElementById(id);

function createProject(name) {
  return {
    id: crypto.randomUUID(), name, folder: null, providers: [], provider: null,
    branches: [{ id: "main", name: "Main" }], branch: "main", drafts: {},
  };
}

function restore() {
  try {
    const saved = JSON.parse(localStorage.getItem(storageKey));
    if (saved?.projects?.some((project) => project.id === saved.active)) return saved;
  } catch {
    // The workspace can start with a new project if saved data cannot be read.
  }
  const project = createProject("My first project");
  return { projects: [project], active: project.id };
}

const state = restore();
const activeProject = () => state.projects.find((project) => project.id === state.active);
const activeBranch = (project) => project.branches.find((branch) => branch.id === project.branch);
const draftKey = (project) => `${project.branch}:${project.provider ?? "unassigned"}`;
const chatKey = (project, provider = project.provider) => `${project.branch}:${provider}`;
const linkedChat = (project, provider = project.provider) => project.chatLinks?.[chatKey(project, provider)];
const modeFor = (project) => project.providerModes?.[project.provider] ?? (linkedChat(project) ? "web" : null);
const apiScope = (project) => `${project.id}:${chatKey(project)}`;
const usesStrictMemory = (project) => Boolean(activeBranch(project).sharedChat) &&
  project.answerModes?.[project.branch] !== "provider";
const transcriptScope = (project) => usesStrictMemory(project) ? `${project.id}:${project.branch}:strict` : apiScope(project);
const threads = new Map();
const pending = new Set();
const resumedHandoffs = new Set();
const fileTokens = new Map();
const emptyThread = [];
const visibleTurns = new Map();
const turnPageSize = 12;
let connectionRevision = 0;
let displayedScope;
let displayedTranscript;

function renderTranscript(project) {
  const scope = transcriptScope(project);
  const transcript = threads.get(scope) ?? emptyThread;
  const limit = visibleTurns.get(scope) ?? turnPageSize;
  if (displayedTranscript?.scope === scope && displayedTranscript.transcript === transcript &&
      displayedTranscript.limit === limit) return;
  displayedTranscript = { scope, transcript, limit };
  get("load-earlier").hidden = transcript.length <= limit;
  get("api-transcript").replaceChildren(...transcript.slice(-limit).map(({ role, content }) => {
    const item = document.createElement("p");
    const speaker = role === "user" ? "You" : usesStrictMemory(project) ? "Shared memory" : providers[project.provider].name;
    item.textContent = `${speaker}: ${content}`;
    return item;
  }));
}

get("load-earlier").addEventListener("click", () => {
  const project = activeProject();
  const scope = transcriptScope(project);
  visibleTurns.set(scope, (visibleTurns.get(scope) ?? turnPageSize) + turnPageSize);
  renderTranscript(project);
});

function renderConnection(project) {
  const provider = project.provider;
  const mode = modeFor(project);
  const strict = mode === "api" && usesStrictMemory(project);
  const revision = ++connectionRevision;
  const scope = transcriptScope(project);
  if (scope !== displayedScope) {
    displayedScope = scope;
    get("api-key").value = "";
    get("api-model").value = "";
    get("api-feedback").textContent = "";
  }
  get("connection-modes").hidden = !provider;
  get("choose-api").textContent = activeBranch(project).sharedChat ? "Use Combined WS chat" : "Use API key";
  get("choose-web").setAttribute("aria-pressed", String(mode === "web"));
  get("choose-api").setAttribute("aria-pressed", String(mode === "api"));
  for (const id of ["open-provider", "link-chat", "unlink-chat", "linked-chat"]) {
    if (mode !== "web") get(id).hidden = true;
  }
  get("api-panel").hidden = mode !== "api";
  get("strict-memory-option").hidden = mode !== "api" || !activeBranch(project).sharedChat;
  get("strict-memory-mode").checked = strict;
  get("api-settings").hidden = strict;
  get("api-chat").hidden = !provider;
  get("send-chat").hidden = mode !== "api";
  get("send-chat").disabled = true;
  const name = strict ? "shared memory" : providers[provider]?.name;
  get("chat-label").textContent = name ? `Message ${name}` : "Message";
  get("draft").placeholder = name ? `Ask ${name}…` : "";
  get("composer-hint").textContent = mode === "web"
    ? "Copy this draft into the provider’s web chat."
    : mode === "api" ? "Verify your API key to send." : "Draft saved locally. Choose a connection to continue.";
  if (mode !== "api") {
    if (displayedTranscript) {
      get("api-transcript").replaceChildren();
      displayedTranscript = undefined;
    }
    if (provider && !mode) get("surface-detail").textContent = "Choose how to connect before opening a chat.";
    return;
  }
  get("surface-detail").textContent = "Chat inside Combined WS with your provider API account.";
  renderTranscript(project);
  if (strict) {
    get("surface-detail").textContent = "Look up saved project evidence and its sources.";
    get("composer-hint").textContent = "Answers cite current shared memory.";
    get("credential-status").textContent = "";
    get("send-chat").disabled = pending.has(scope);
    return;
  }
  get("credential-status").textContent = "Checking saved API connection…";
  void window.desktop.apiStatus(provider).then((result) => {
    if (revision !== connectionRevision) return;
    get("credential-status").textContent = result.error ?? (result.model ? `Verified model: ${result.model}` : "Add and verify a key to start.");
    get("send-chat").disabled = !result.model || pending.has(scope);
    if (result.model) get("composer-hint").textContent = activeBranch(project).sharedChat?.conversation
      ? "Sends through your provider API with relevant saved memory."
      : "Sends through your provider API.";
    get("remove-key").hidden = !result.model;
    if (!result.model) get("api-settings").open = true;
  }).catch(() => {
    if (revision === connectionRevision) get("credential-status").textContent = "Unable to read the API connection.";
  });
}

function selectMode(mode) {
  const project = activeProject();
  project.providerModes ??= {};
  project.providerModes[project.provider] = mode;
  update();
}

get("choose-web").addEventListener("click", () => selectMode("web"));
get("choose-api").addEventListener("click", () => selectMode("api"));
get("strict-memory-mode").addEventListener("change", (event) => {
  const project = activeProject();
  project.answerModes ??= {};
  project.answerModes[project.branch] = event.target.checked ? "strict" : "provider";
  update();
});

get("api-config").addEventListener("submit", async (event) => {
  event.preventDefault();
  const provider = activeProject().provider;
  const key = get("api-key");
  const submit = event.currentTarget.querySelector('button:not([type])');
  submit.disabled = true;
  get("api-feedback").textContent = "Verifying key…";
  try {
    const request = window.desktop.apiConnect(provider, key.value.trim(), get("api-model").value.trim());
    key.value = "";
    const result = await request;
    if (activeProject().provider === provider) {
      get("api-feedback").textContent = result.error ?? "API key verified and saved.";
      if (!result.error) get("api-settings").open = false;
      renderConnection(activeProject());
    }
  } catch {
    if (activeProject().provider === provider) get("api-feedback").textContent = "Unable to verify the key.";
  } finally {
    submit.disabled = false;
  }
});

get("remove-key").addEventListener("click", async () => {
  const provider = activeProject().provider;
  const result = await window.desktop.apiRemove(provider);
  if (activeProject().provider !== provider) return;
  get("api-feedback").textContent = result.error ?? "API key removed.";
  renderConnection(activeProject());
});

get("api-chat").addEventListener("submit", async (event) => {
  event.preventDefault();
  const project = activeProject();
  const scope = transcriptScope(project);
  const prompt = get("draft");
  const content = prompt.value.trim();
  if (modeFor(project) !== "api" || get("send-chat").disabled || !content || pending.has(scope)) return;
  const provider = project.provider;
  const sharedChat = activeBranch(project).sharedChat;
  const strict = usesStrictMemory(project);
  const link = sharedChat?.conversation ? sharedChat : null;
  const messages = [...(threads.get(scope) ?? []).slice(-40), { role: "user", content }];
  pending.add(scope);
  get("send-chat").disabled = true;
  get("api-feedback").textContent = strict || link ? "Retrieving saved memory…" : "Waiting for response…";
  let result;
  let reference = "";
  try {
    if (strict) {
      const handoffId = sharedChat.handoff;
      if (handoffId && !resumedHandoffs.has(scope)) {
        const handoff = await window.desktop.handoff(project.id, sharedChat, "resume", {
          handoff_id: handoffId, conversation_id: sharedChat.conversation, query: content.slice(0, 2000),
        });
        if (handoff.status === "ready") resumedHandoffs.add(scope);
        result = { text: describeHandoff(handoff) || handoff.detail };
      } else {
        const evidence = await window.desktop.answerFromMemory(project.id, sharedChat, content);
        result = { text: describePassages(evidence.passages) || evidence.detail };
      }
    } else {
      if (link) reference = await window.desktop.chatMemory(project.id, link, content.slice(0, 2000), crypto.randomUUID());
      if (transcriptScope(activeProject()) === scope) get("api-feedback").textContent = "Waiting for response…";
      result = await window.desktop.apiSend(provider, messages, reference);
    }
  } catch (error) {
    result = { error: error.message || "The request could not be completed." };
  } finally {
    pending.delete(scope);
  }
  if (result.text) threads.set(scope, [...messages, { role: "assistant", content: result.text.slice(0, 20000) }]);
  if (transcriptScope(activeProject()) !== scope || modeFor(activeProject()) !== "api") return;
  get("api-feedback").textContent = result.error ?? (!strict && link && !reference ? "No saved memory matched this message." : "");
  if (!result.error && prompt.value.trim() === content) {
    prompt.value = "";
    delete project.drafts[draftKey(project)];
    persist();
  }
  renderConnection(activeProject());
});
function showNotice(message) {
  const notice = get("notice");
  notice.textContent = message;
  notice.hidden = !message;
}

function persist() {
  try {
    localStorage.setItem(storageKey, JSON.stringify(state));
    showNotice("");
  } catch {
    showNotice("Changes could not be saved to this device.");
  }
}

function button(label, className, action) {
  const item = document.createElement("button");
  item.type = "button";
  item.textContent = label;
  item.className = className;
  item.addEventListener("click", action);
  return item;
}

function render() {
  const project = activeProject();
  const provider = providers[project.provider];
  const link = linkedChat(project);
  const branch = activeBranch(project);
  get("current-project").textContent = project.name;
  get("project-list").replaceChildren(...state.projects.map((entry) => {
    const item = button(entry.name, "project-item", () => {
      state.active = entry.id;
      update();
    });
    if (entry.id === project.id) item.setAttribute("aria-current", "true");
    return item;
  }));
  const branchPicker = get("branch-picker");
  branchPicker.replaceChildren(...project.branches.map((entry) => new Option(entry.name, entry.id)));
  branchPicker.value = project.branch;
  get("provider-list").replaceChildren(...Object.entries(providers).map(([id, details]) => {
    const added = project.providers.includes(id);
    const selected = id === project.provider;
    const item = button(details.name, selected ? "provider-tab active" : "provider-tab", () => {
      if (!added) project.providers.push(id);
      project.provider = id;
      update();
      if (modeFor(project) === "web" && linkedChat(project)) void openInBrowser();
    });
    item.dataset.provider = id;
    item.dataset.added = String(added);
    const stateLabel = document.createElement("small");
    stateLabel.textContent = !added ? "Add to project" : project.providerModes?.[id] === "api"
      ? "API mode" : linkedChat(project, id) ? "Chat linked" : "Set up provider";
    item.append(stateLabel);
    item.setAttribute("aria-label", added ? details.name : `Add ${details.name} to project`);
    item.setAttribute("aria-pressed", String(selected));
    return item;
  }));
  get("surface-icon").textContent = provider?.icon ?? "✦";
  get("surface-heading").textContent = provider ? provider.name : "Set up your web chats";
  get("surface-detail").textContent = provider
    ? link ? `Linked to the ${branch.name} branch. Opens in your browser.` : `Link an existing ${provider.name} chat to ${branch.name}, or open the provider to start one.`
    : "Choose ChatGPT, Claude, or Gemini in the sidebar to get started.";
  get("open-provider").hidden = !provider;
  get("open-provider").textContent = link ? "Open linked chat" : `Open ${provider?.name ?? "web chat"}`;
  get("linked-chat").hidden = !link;
  get("linked-chat").textContent = link ?? "";
  get("link-chat").hidden = !provider;
  get("link-chat").textContent = link ? "Change link" : "Link existing chat";
  get("unlink-chat").hidden = !link;
  const inheritsMemory = Boolean(branch.sharedChat?.conversation);
  get("inherited-memory").hidden = !inheritsMemory;
  get("inherited-memory").textContent = inheritsMemory
    ? `Saved memory from ${project.branches.find((entry) => entry.id === branch.parentId)?.name ?? "the parent branch"} is available.` : "";
  get("preview-chat-memory").hidden = !inheritsMemory;
  get("draft").value = project.drafts[draftKey(project)] ?? "";
  get("folder-path").textContent = project.folder ?? "Attach a folder to associate it with this project.";
  get("attach-folder").textContent = project.folder ? "Change folder" : "Attach folder";
  get("detach-folder").hidden = !project.folder;
  renderConnection(project);
}

function update() {
  persist();
  render();
}

function bindNameDialog(type, submit) {
  const field = get(`${type}-name`);
  const dialog = get(`${type}-dialog`);
  const form = get(`${type}-form`);
  get(`new-${type}`).addEventListener("click", () => {
    form.reset();
    field.setCustomValidity("");
    dialog.showModal();
    field.focus();
  });
  field.addEventListener("input", () => field.setCustomValidity(""));
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const name = field.value.trim();
    if (!name) {
      field.setCustomValidity("Enter a name.");
      field.reportValidity();
      return;
    }
    submit(name, new FormData(form));
    dialog.close();
    update();
  });
}

bindNameDialog("project", (name, values) => {
  const project = createProject(name);
  project.providers = Object.keys(providers).filter((id) => values.getAll("provider").includes(id));
  project.provider = project.providers[0] ?? null;
  state.projects.push(project);
  state.active = project.id;
});
bindNameDialog("branch", (name) => {
  const project = activeProject();
  const branch = { id: crypto.randomUUID(), name };
  project.branches.push(branch);
  project.branch = branch.id;
});

const chatInstanceDialog = get("chat-instance-dialog");
const chatWorkspace = get("chat-instance-workspace");
const chatProject = get("chat-instance-project");
const chatParent = get("chat-instance-parent");
const chatInstanceStatus = get("chat-instance-status");
const createParentButton = get("chat-instance-create-parent");
let chatCreationAttempt;
let parentCreationAttempt;
let chatSetup;

function chooseChatTarget(select, choices, prompt, preferredId, preferredName) {
  const byId = new Map(choices.map((choice) => [choice.id, choice]));
  const branchLabel = (choice) => {
    const names = [choice.name];
    const seen = new Set([choice.id]);
    for (let parent = byId.get(choice.parent_id); parent && !seen.has(parent.id); parent = byId.get(parent.parent_id)) {
      seen.add(parent.id);
      names.unshift(parent.name);
    }
    return names.join(" / ");
  };
  select.replaceChildren(new Option(prompt, ""), ...choices.map((entry) => new Option(branchLabel(entry), entry.id)));
  const sameName = preferredName ? choices.filter((entry) => entry.name.toLowerCase() === preferredName.toLowerCase()) : [];
  select.value = byId.has(preferredId) ? preferredId : sameName.length === 1 ? sameName[0].id :
    choices.length === 1 ? choices[0].id : "";
}

function selectedChatParent(setup) {
  if (setup.parent.sharedChat) return setup.parent.sharedChat;
  if (!chatWorkspace.value || !chatProject.value || !chatParent.value) return null;
  return { workspace: chatWorkspace.value, project: chatProject.value, branch: chatParent.value };
}

function renderChatSetup(setup) {
  const linked = Boolean(setup.parent.sharedChat);
  const connected = setup.connected;
  const linkedSummary = get("chat-instance-linked");
  linkedSummary.hidden = !linked;
  linkedSummary.textContent = linked ? `Parent branch: ${setup.parent.name}` : "";
  get("chat-instance-targets").hidden = linked || !connected;
  get("chat-instance-connect").hidden = connected || setup.busy;
  chatWorkspace.disabled = setup.busy || chatWorkspace.options.length < 2;
  chatProject.disabled = setup.busy || chatProject.options.length < 2;
  chatParent.disabled = setup.busy || chatParent.options.length < 2;
  createParentButton.hidden = linked || !connected || !setup.emptyProject;
  createParentButton.textContent = `Create parent branch “${setup.parent.name}”`;
  createParentButton.disabled = setup.busy;
  const submit = get("chat-instance-submit");
  submit.disabled = setup.busy || !connected || !selectedChatParent(setup);
  const linkParent = get("chat-instance-link-parent");
  linkParent.hidden = linked || !connected || Boolean(setup.handoff);
  linkParent.disabled = submit.disabled;
}

function resetChatTargets() {
  chooseChatTarget(chatWorkspace, [], "Choose a workspace");
  chooseChatTarget(chatProject, [], "Choose a project");
  chooseChatTarget(chatParent, [], "Choose a branch");
}

async function discoverChatBranches(setup) {
  const workspace = chatWorkspace.value;
  const project = chatProject.value;
  setup.emptyProject = false;
  chooseChatTarget(chatParent, [], "Choose a branch");
  if (!workspace || !project) return;
  const branches = await window.desktop.chatTargets(setup.project.id, workspace, project);
  if (chatSetup !== setup) return;
  chooseChatTarget(chatParent, branches, "Choose a branch", null, setup.parent.name);
  setup.emptyProject = branches.length === 0;
  if (setup.emptyProject) chatInstanceStatus.textContent = "This project has no active branches. Create a parent branch to continue.";
}

async function discoverChatProjects(setup) {
  chooseChatTarget(chatProject, [], "Choose a project");
  chooseChatTarget(chatParent, [], "Choose a branch");
  setup.emptyProject = false;
  if (!chatWorkspace.value) return;
  const workspace = chatWorkspace.value;
  const projects = await window.desktop.chatTargets(setup.project.id, workspace);
  if (chatSetup !== setup) return;
  const preferred = setup.preferred?.workspace === workspace ? setup.preferred.project : null;
  chooseChatTarget(chatProject, projects, "Choose a project", preferred, setup.project.name);
  if (!projects.length) chatInstanceStatus.textContent = "This workspace has no projects you can use to create a chat.";
  await discoverChatBranches(setup);
}

function resetChatConnection(setup) {
  setup.connected = false;
  setup.emptyProject = false;
  resetChatTargets();
}

const needsMemoryConnection = (error) => /Connect shared memory for this project|connection expired/i.test(error.message);

async function updateChatTargets(setup, load) {
  setup.busy = true;
  const loading = "Loading shared memory choices…";
  chatInstanceStatus.textContent = loading;
  renderChatSetup(setup);
  try {
    await load();
  } catch (error) {
    if (chatSetup === setup) {
      if (needsMemoryConnection(error)) resetChatConnection(setup);
      chatInstanceStatus.textContent = error.message || "Shared memory choices could not be loaded.";
    }
  } finally {
    if (chatSetup === setup) {
      setup.busy = false;
      if (chatInstanceStatus.textContent === loading) chatInstanceStatus.textContent = "";
      renderChatSetup(setup);
    }
  }
}

async function connectChatTargets(setup) {
  await updateChatTargets(setup, async () => {
    const localId = setup.project.id;
    let connected = await window.desktop.memoryConnectionStatus(localId);
    const storedParent = setup.parent.sharedChat;
    if (!connected && fileTokens.has(localId)) {
      try {
        await window.desktop.connectMemory(localId, fileTokens.get(localId), storedParent);
      } catch (error) {
        if (/HTTP (401|403)/.test(error.message)) fileTokens.delete(localId);
        throw error;
      }
      connected = true;
    }
    if (chatSetup !== setup) return;
    setup.connected = connected;
    if (!connected) {
      chatInstanceStatus.textContent = "Connect shared memory for this project to continue.";
      return;
    }
    if (storedParent) {
      await window.desktop.chatTargets(localId, storedParent.workspace, storedParent.project);
    } else {
      const workspaces = await window.desktop.chatTargets(localId);
      if (chatSetup !== setup) return;
      chooseChatTarget(chatWorkspace, workspaces, "Choose a workspace", setup.preferred?.workspace);
      if (!workspaces.length) chatInstanceStatus.textContent = "No shared workspaces are available for this connection.";
      await discoverChatProjects(setup);
    }
  });
}

get("new-chat-instance").addEventListener("click", () => openChatInstance());

function openChatInstance(handoff) {
  const project = activeProject();
  const parent = activeBranch(project);
  const preferred = parent.sharedChat ?? project.sharedMemoryProject ?? project.fileConnection;
  chatSetup = { project, parent, preferred, handoff, connected: false, busy: false, emptyProject: false };
  get("chat-instance-form").reset();
  const handoffLabel = get("chat-instance-handoff");
  handoffLabel.hidden = !handoff;
  handoffLabel.textContent = handoff ? `Continue from ${handoff.title}` : "";
  const label = `${parent.name.slice(0, 68).trimEnd()} branch`;
  const existingNames = new Set(project.branches.map((entry) => entry.name.toLowerCase()));
  let name = label;
  for (let number = 2; existingNames.has(name.toLowerCase()); number += 1) name = `${label} ${number}`;
  get("chat-instance-name").value = name;
  resetChatTargets();
  chatInstanceStatus.textContent = "";
  renderChatSetup(chatSetup);
  chatInstanceDialog.showModal();
  get("chat-instance-name").select();
  void connectChatTargets(chatSetup);
}
chatInstanceDialog.addEventListener("close", () => {
  if (chatInstanceDialog.open) return;
  chatSetup = undefined;
});
get("chat-instance-connect").addEventListener("click", () => {
  const setup = chatSetup;
  openMemoryConnection(setup.project, setup.parent.sharedChat, () => {
    if (chatSetup === setup) void connectChatTargets(setup);
  });
});
chatInstanceDialog.addEventListener("cancel", (event) => {
  if (chatSetup?.creating) event.preventDefault();
});
chatWorkspace.addEventListener("change", () => {
  const setup = chatSetup;
  void updateChatTargets(setup, () => discoverChatProjects(setup));
});
chatProject.addEventListener("change", () => {
  const setup = chatSetup;
  void updateChatTargets(setup, () => discoverChatBranches(setup));
});
chatParent.addEventListener("change", () => renderChatSetup(chatSetup));
createParentButton.addEventListener("click", () => {
  const setup = chatSetup;
  const link = { workspace: chatWorkspace.value, project: chatProject.value };
  const name = setup.parent.name;
  const fingerprint = JSON.stringify([link, setup.parent.id, name]);
  if (parentCreationAttempt?.fingerprint !== fingerprint) {
    parentCreationAttempt = { fingerprint, requestId: crypto.randomUUID() };
  }
  void updateChatTargets(setup, async () => {
    const branch = await window.desktop.createChatParent(setup.project.id, link, name, parentCreationAttempt.requestId);
    if (chatSetup !== setup) return;
    parentCreationAttempt = undefined;
    setup.emptyProject = false;
    chooseChatTarget(chatParent, [{ id: branch.branch_id, name: branch.name }], "Choose a branch");
  });
});
get("chat-instance-link-parent").addEventListener("click", () => {
  const setup = chatSetup;
  const link = selectedChatParent(setup);
  if (!link || setup.busy || !setup.connected) return;
  setup.parent.sharedChat = link;
  setup.project.sharedMemoryProject = { workspace: link.workspace, project: link.project };
  chatInstanceDialog.close();
  update();
  get("handoffs").click();
});
get("chat-instance-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const setup = chatSetup;
  if (!setup || setup.busy || !setup.connected) return;
  const { project, parent } = setup;
  const link = selectedChatParent(setup);
  if (!link) return;
  const name = get("chat-instance-name").value.trim();
  const handoffId = setup.handoff?.handoff_id;
  const fingerprint = JSON.stringify([project.id, parent.id, link, name, handoffId]);
  if (chatCreationAttempt?.fingerprint !== fingerprint) {
    chatCreationAttempt = { fingerprint, requestId: crypto.randomUUID() };
  }
  const cancel = event.currentTarget.querySelector(".cancel");
  setup.creating = setup.busy = true;
  cancel.disabled = true;
  renderChatSetup(setup);
  chatInstanceStatus.textContent = "Creating chat instance…";
  try {
    const chat = await window.desktop.newChatInstance(project.id, link, name, chatCreationAttempt.requestId, handoffId);
    parent.sharedChat ??= link;
    project.sharedMemoryProject = { workspace: link.workspace, project: link.project };
    if (!project.branches.some((branch) => branch.id === chat.branch_id)) {
      project.branches.push({
        id: chat.branch_id, name: chat.name, parentId: parent.id,
        sharedChat: { ...link, branch: chat.branch_id, conversation: chat.conversation_id, handoff: chat.handoff_id },
      });
    }
    project.branch = chat.branch_id;
    if (chat.handoff_id) {
      const destination = setup.handoff.target_provider;
      if (!project.providers.includes(destination)) project.providers.push(destination);
      project.provider = destination;
      project.providerModes ??= {};
      project.providerModes[destination] = "api";
      project.answerModes ??= {};
      project.answerModes[chat.branch_id] = "strict";
    }
    chatCreationAttempt = undefined;
    chatInstanceDialog.close();
    update();
    if (!get("api-chat").hidden) get("draft").focus();
  } catch (error) {
    if (needsMemoryConnection(error)) resetChatConnection(setup);
    chatInstanceStatus.textContent = error.message || "The chat could not be created. Try again.";
  } finally {
    cancel.disabled = false;
    if (chatSetup === setup) {
      setup.creating = setup.busy = false;
      renderChatSetup(setup);
    }
  }
});

function describePassages(passages) {
  return passages.map((item) => {
    const citation = [`${item.source_id} v${item.version} · ${item.provider}`, ...item.source_refs].join(" · ");
    return `${item.quote}\n[${citation}]`;
  }).join("\n\n");
}

function describeHandoff(result) {
  return [
    result.objective && `Objective\n${result.objective}`,
    result.last_completed && `Last completed\n${result.last_completed}`,
    result.next_action && `Proposed next action\n${result.next_action}`,
    result.blockers.length && `Blockers\n${result.blockers.join("\n")}`,
    result.open_questions.length && `Open questions\n${result.open_questions.join("\n")}`,
    describePassages(result.passages),
    result.status !== "ready" && result.status !== "draft" && result.detail,
  ].filter(Boolean).join("\n\n");
}

const handoffDialog = get("handoff-dialog");
const handoffForm = get("handoff-form");
const handoffChoice = get("handoff-choice");
const handoffStatus = get("handoff-status");
let handoffSession;

get("handoffs").addEventListener("click", () => {
  const project = activeProject();
  const branch = activeBranch(project);
  handoffSession = { project, link: branch.sharedChat };
  handoffForm.reset();
  get("handoff-link-branch").hidden = Boolean(branch.sharedChat);
  if (project.provider === "claude") {
    get("handoff-source").value = "claude";
    get("handoff-destination").value = "chatgpt";
  }
  renderHandoff();
  handoffDialog.showModal();
  if (!branch.sharedChat) handoffStatus.textContent = "Link this branch to shared memory to use handoffs.";
});

get("handoff-close").addEventListener("click", () => handoffDialog.close());
get("handoff-link-branch").addEventListener("click", () => {
  handoffDialog.close();
  openChatInstance();
});
handoffDialog.addEventListener("close", () => { if (!handoffDialog.open) handoffSession = undefined; });

function renderHandoff(result) {
  const preview = get("handoff-preview");
  preview.textContent = result ? describeHandoff(result) : "";
  preview.hidden = !preview.textContent;
  handoffStatus.textContent = result?.detail ?? "";
  get("handoff-approve").hidden = result?.status !== "draft";
  get("handoff-continue").hidden = result?.status !== "ready";
  const source = result?.handoff && result.handoff.source_branch_id === handoffSession.link?.branch;
  get("handoff-edit").hidden = !source;
  get("handoff-archive").hidden = !source;
  get("handoff-edit").textContent = result?.status === "needs_review" ? "Revise for review" : "Edit handoff";
  handoffChoice.replaceChildren(new Option("Select a handoff", ""), ...(result?.choices ?? []).map(
    (choice) => new Option(choice.title, choice.handoff_id),
  ));
  handoffChoice.hidden = handoffChoice.options.length === 1;
  get("handoff-choice-label").hidden = handoffChoice.hidden;
  handoffSession.result = result;
}

async function requestHandoff(operation, body = {}) {
  const session = handoffSession;
  if (!session?.link || session.busy) return;
  session.busy = true;
  if (operation === "drafts" || operation === "resume") session.selection = operation;
  get("handoff-approve").hidden = true;
  get("handoff-continue").hidden = true;
  get("handoff-edit").hidden = true;
  get("handoff-archive").hidden = true;
  handoffStatus.textContent = "Checking the handoff…";
  try {
    const result = await window.desktop.handoff(session.project.id, session.link, operation, body);
    if (handoffSession === session) {
      if (operation === "save" && result.handoff) session.edit = undefined;
      renderHandoff(result);
    }
  } catch (error) {
    if (handoffSession === session) {
      renderHandoff(session.result);
      handoffStatus.textContent = error.message;
    }
  } finally {
    session.busy = false;
  }
}

get("handoff-drafts").addEventListener("click", () => void requestHandoff("drafts"));
get("handoff-ready").addEventListener("click", () => void requestHandoff("resume", {
  conversation_id: handoffSession.link?.conversation,
}));
handoffChoice.addEventListener("change", () => {
  if (handoffChoice.value) void requestHandoff(handoffSession.selection, {
    handoff_id: handoffChoice.value,
    conversation_id: handoffSession.selection === "resume" ? handoffSession.link?.conversation : undefined,
  });
});
handoffForm.addEventListener("submit", (event) => {
  event.preventDefault();
  const session = handoffSession;
  const lines = (id) => get(id).value.split("\n").map((line) => line.trim()).filter(Boolean);
  const body = {
    title: get("handoff-title").value.trim(), objective: get("handoff-objective").value.trim(),
    last_completed: get("handoff-completed").value.trim(), next_action: get("handoff-next").value.trim(),
    source_provider: get("handoff-source").value, target_provider: get("handoff-destination").value,
    source_conversation_id: session.link?.conversation, blockers: lines("handoff-blockers"),
    open_questions: lines("handoff-questions"),
  };
  if (session.edit) {
    const edit = session.edit;
    Object.assign(body, {
      handoff_id: edit.handoff_id, expected_revision: edit.revision,
      source_conversation_id: edit.source_conversation_id,
      destination_branch_id: edit.destination_branch_id,
      destination_conversation_id: edit.destination_conversation_id,
    });
  }
  if ([body.blockers, body.open_questions].some((items) => items.length > 8 || items.some((item) => item.length > 300))) {
    handoffStatus.textContent = "Use up to eight blockers and eight questions, with 300 characters per line.";
    return;
  }
  const fingerprint = JSON.stringify(body);
  if (session.draft?.fingerprint !== fingerprint) session.draft = { fingerprint, id: crypto.randomUUID() };
  void requestHandoff("save", { ...body, request_id: session.draft.id });
});
get("handoff-approve").addEventListener("click", () => {
  const handoff = handoffSession.result.handoff;
  void requestHandoff("review", { handoff_id: handoff.handoff_id, revision: handoff.revision, action: "ready" });
});
get("handoff-edit").addEventListener("click", () => {
  const result = handoffSession.result;
  handoffSession.edit = result.handoff;
  get("handoff-title").value = result.status === "needs_review" ? "" : result.handoff.title;
  get("handoff-objective").value = result.objective ?? "";
  get("handoff-completed").value = result.last_completed ?? "";
  get("handoff-next").value = result.next_action ?? "";
  get("handoff-source").value = result.handoff.source_provider;
  get("handoff-destination").value = result.handoff.target_provider;
  get("handoff-blockers").value = result.blockers.join("\n");
  get("handoff-questions").value = result.open_questions.join("\n");
  handoffStatus.textContent = "Edit the work notes and save them for a new review.";
  get("handoff-title").focus();
});
get("handoff-archive").addEventListener("click", () => {
  const handoff = handoffSession.result.handoff;
  if (window.confirm("Archive this handoff? It will stop appearing in continuation results.")) {
    void requestHandoff("review", { handoff_id: handoff.handoff_id, revision: handoff.revision, action: "archive" });
  }
});
get("handoff-continue").addEventListener("click", () => {
  const handoff = handoffSession.result.handoff;
  handoffDialog.close();
  openChatInstance(handoff);
});

const memoryConnectionDialog = get("memory-connection-dialog");
const memoryConnectionStatus = get("memory-connection-status");
const memoryConnectionToken = get("memory-connection-token");
const disconnectMemory = get("memory-connection-disconnect");
let memoryConnection;

function openMemoryConnection(project, link, onChange) {
  const connection = { project, link, onChange, busy: false };
  memoryConnection = connection;
  get("memory-connection-project").textContent = project.name;
  memoryConnectionToken.value = "";
  memoryConnectionStatus.textContent = "";
  disconnectMemory.hidden = true;
  memoryConnectionDialog.showModal();
  void window.desktop.memoryConnectionStatus(project.id).then((connected) => {
    if (memoryConnection !== connection || connection.busy) return;
    disconnectMemory.hidden = !connected;
    if (connected) memoryConnectionStatus.textContent = "Shared memory is connected for this project.";
  }).catch((error) => {
    if (memoryConnection === connection && !connection.busy) memoryConnectionStatus.textContent = error.message;
  });
}

async function changeMemoryConnection(operation, successMessage) {
  const connection = memoryConnection;
  if (!connection || connection.busy) return;
  connection.busy = true;
  const controls = get("memory-connection-form").querySelectorAll("button, input");
  controls.forEach((control) => { control.disabled = true; });
  memoryConnectionStatus.textContent = "Updating shared memory connection…";
  try {
    const result = await operation(connection);
    memoryConnectionDialog.close();
    showNotice(successMessage(result));
    connection.onChange?.();
  } catch (error) {
    memoryConnectionStatus.textContent = error.message || "Shared memory connection could not be updated.";
  } finally {
    connection.busy = false;
    controls.forEach((control) => { control.disabled = false; });
  }
}

get("manage-memory-connection").addEventListener("click", () => {
  const project = activeProject();
  openMemoryConnection(project, activeBranch(project).sharedChat);
});
get("memory-connection-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const token = memoryConnectionToken.value.trim();
  memoryConnectionToken.value = "";
  void changeMemoryConnection(
    ({ project, link }) => window.desktop.connectMemory(project.id, token, link),
    ({ persisted }) => persisted ? "Shared memory connected." : "Shared memory connected for this session.",
  );
});
disconnectMemory.addEventListener("click", () => {
  void changeMemoryConnection(async ({ project }) => {
    await window.desktop.disconnectMemory(project.id);
    fileTokens.delete(project.id);
  }, () => "Shared memory disconnected.");
});
memoryConnectionDialog.addEventListener("cancel", (event) => {
  if (memoryConnection?.busy) event.preventDefault();
});
memoryConnectionDialog.addEventListener("close", () => {
  if (memoryConnectionDialog.open) return;
  memoryConnectionToken.value = "";
  memoryConnection = undefined;
});

const chatMemoryDialog = get("chat-memory-dialog");
let previewedMemory = "";
let memoryPreviewRevision = 0;
function openMemoryDialog() {
  get("chat-memory-status").textContent = "";
  get("chat-memory-connect").hidden = true;
  chatMemoryDialog.showModal();
}
get("preview-chat-memory").addEventListener("click", openMemoryDialog);
get("chat-memory-connect").addEventListener("click", () => {
  const project = activeProject();
  openMemoryConnection(project, activeBranch(project).sharedChat, () => {
    if (chatMemoryDialog.open) get("chat-memory-form").requestSubmit();
  });
});
chatMemoryDialog.addEventListener("close", () => {
  memoryPreviewRevision += 1;
  previewedMemory = "";
  get("chat-memory-preview").textContent = "";
  get("chat-memory-preview").hidden = true;
  get("copy-chat-memory").disabled = true;
});
get("chat-memory-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const project = activeProject();
  const link = activeBranch(project).sharedChat;
  const query = get("draft").value.trim().slice(0, 2000) || "Current project decisions and requirements";
  const submit = event.currentTarget.querySelector('button[type="submit"]');
  const status = get("chat-memory-status");
  const preview = get("chat-memory-preview");
  const revision = ++memoryPreviewRevision;
  submit.disabled = true;
  get("copy-chat-memory").disabled = true;
  get("chat-memory-connect").hidden = true;
  preview.hidden = true;
  status.textContent = "Retrieving saved memory…";
  try {
    const result = await window.desktop.chatMemory(project.id, link, query, crypto.randomUUID());
    if (revision !== memoryPreviewRevision || !chatMemoryDialog.open) return;
    previewedMemory = result;
    preview.textContent = result;
    preview.hidden = !result;
    get("copy-chat-memory").disabled = !result;
    status.textContent = result ? "Memory loaded." : "No saved memory matched this query.";
  } catch (error) {
    if (revision === memoryPreviewRevision) {
      get("chat-memory-connect").hidden = !needsMemoryConnection(error);
      status.textContent = error.message || "Could not load saved memory.";
    }
  } finally {
    submit.disabled = false;
  }
});
get("copy-chat-memory").addEventListener("click", async () => {
  if (!previewedMemory) return;
  try {
    await window.desktop.copyDraft(previewedMemory);
    if (chatMemoryDialog.open) get("chat-memory-status").textContent = "Memory copied.";
  } catch {
    if (chatMemoryDialog.open) get("chat-memory-status").textContent = "Memory could not be copied.";
  }
});

async function openInBrowser() {
  const project = activeProject();
  if (!project.provider) return;
  try {
    await window.desktop.openProvider(project.provider, linkedChat(project));
  } catch {
    showNotice("The provider website could not be opened.");
  }
}
get("open-provider").addEventListener("click", openInBrowser);
get("link-chat").addEventListener("click", () => {
  const project = activeProject();
  get("link-heading").textContent = `Link ${providers[project.provider].name} web chat`;
  get("chat-url").value = linkedChat(project) ?? "";
  get("link-error").hidden = true;
  get("link-dialog").showModal();
});
get("link-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const project = activeProject();
  const key = chatKey(project);
  const save = get("save-link");
  const error = get("link-error");
  save.disabled = true;
  try {
    const link = await window.desktop.validateChat(project.provider, get("chat-url").value.trim());
    if (!link) {
      error.textContent = "Paste the URL from the selected provider’s chat or project page.";
      error.hidden = false;
      return;
    }
    if (!get("link-dialog").open) return;
    project.chatLinks ??= {};
    project.chatLinks[key] = link;
    get("link-dialog").close();
    update();
  } catch {
    error.textContent = "This link could not be saved.";
    error.hidden = false;
  } finally {
    save.disabled = false;
  }
});
get("unlink-chat").addEventListener("click", () => {
  const project = activeProject();
  delete project.chatLinks[chatKey(project)];
  update();
});
get("copy-draft").addEventListener("click", async () => {
  const draft = get("draft").value;
  if (!draft) return;
  try {
    await window.desktop.copyDraft(draft);
    showNotice("Draft copied.");
  } catch {
    showNotice("Draft could not be copied.");
  }
});
get("manage-files").addEventListener("click", () => {
  const project = activeProject();
  get("file-token").value = fileTokens.get(project.id) ?? "";
  get("project-files").replaceChildren();
  get("file-status").textContent = "";
  get("files-dialog").showModal();
});
get("files-dialog").addEventListener("close", () => { get("file-token").value = ""; });
get("file-connection").addEventListener("submit", async (event) => {
  event.preventDefault();
  const project = activeProject();
  const token = get("file-token").value.trim();
  const upload = event.submitter?.value === "upload";
  const buttons = [...event.currentTarget.querySelectorAll("button")];
  const status = get("file-status");
  buttons.forEach((button) => { button.disabled = true; });
  try {
    status.textContent = "Connecting project…";
    const { workspace, project: projectId } = project.fileConnection ??
      await window.desktop.linkFileProject(project.id, project.name, token);
    status.textContent = upload ? "Choose files to upload…" : "Loading files…";
    const results = upload ? await window.desktop.uploadFiles(workspace, projectId, token) : [];
    const files = await window.desktop.listFiles(workspace, projectId, token);
    project.fileConnection = { workspace, project: projectId };
    fileTokens.set(project.id, token);
    persist();
    get("project-files").replaceChildren(...files.map((file) => {
      const item = document.createElement("li");
      item.append(`${file.filename} (${file.byte_size.toLocaleString()} bytes) `);
      item.append(button("Download", "button", async () => {
        try {
          if (await window.desktop.downloadFile(workspace, projectId, token, file._id, file.filename)) {
            status.textContent = "File downloaded.";
          }
        } catch (error) {
          status.textContent = error.message;
        }
      }));
      return item;
    }));
    const failures = results.filter((result) => result.error);
    status.textContent = results.length
      ? `Uploaded ${results.length - failures.length} of ${results.length}. ${failures.map((file) => `${file.filename}: ${file.error}`).join(" ")}`.trim()
      : `${files.length} file(s) listed.`;
  } catch (error) {
    status.textContent = error.message;
  } finally {
    buttons.forEach((button) => { button.disabled = false; });
  }
});
for (const cancel of document.querySelectorAll(".cancel")) {
  cancel.addEventListener("click", () => cancel.closest("dialog").close());
}
get("branch-picker").addEventListener("change", (event) => {
  activeProject().branch = event.target.value;
  update();
});
get("draft").addEventListener("input", (event) => {
  const project = activeProject();
  project.drafts[draftKey(project)] = event.target.value;
  persist();
});
get("attach-folder").addEventListener("click", async () => {
  const project = activeProject();
  try {
    const folder = await window.desktop.pickFolder();
    if (folder) {
      project.folder = folder;
      update();
    }
  } catch {
    showNotice("The folder picker could not be opened.");
  }
});
get("detach-folder").addEventListener("click", () => {
  activeProject().folder = null;
  update();
});

async function checkApi() {
  const status = get("api-status");
  const retry = get("retry-api");
  status.textContent = "Checking local API…";
  retry.disabled = true;
  try {
    const health = await window.desktop.checkApi();
    status.textContent = `Local API ${health}`;
  } catch {
    status.textContent = "Local API unavailable";
  } finally {
    retry.disabled = false;
  }
}

get("retry-api").addEventListener("click", checkApi);
render();
void checkApi();
