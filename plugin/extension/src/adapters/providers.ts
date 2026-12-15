import type { ProviderType } from "@combined-ws/contracts";

type Rule = { selector: string; role: "user" | "assistant" | "attribute"; body?: string };

const adapters = {
  "chatgpt.com": {
    provider: "chatgpt", path: /\/(?:g\/[A-Za-z0-9_-]+\/)?c\/([A-Za-z0-9_-]{1,120})\/?$/,
    turns: [{ selector: "[data-message-author-role]", role: "attribute" }],
    composer: "#prompt-textarea[contenteditable='true'], textarea#prompt-textarea",
  },
  "claude.ai": {
    provider: "claude", path: /^\/chat\/([A-Za-z0-9_-]{1,120})\/?$/,
    turns: [
      { selector: "[data-testid='user-message']", role: "user" },
      { selector: "[data-testid='assistant-message'], .font-claude-response", role: "assistant" },
    ],
    composer: "[contenteditable='true'][role='textbox'], div.tiptap[contenteditable='true']",
  },
  "gemini.google.com": {
    provider: "gemini", path: /^\/app\/([A-Za-z0-9_-]{1,120})\/?$/,
    turns: [
      { selector: "user-query", role: "user", body: ".query-text, [data-test-id='query-text']" },
      { selector: "model-response", role: "assistant", body: "message-content" },
    ],
    composer: "rich-textarea [contenteditable='true'][role='textbox'], .ql-editor[contenteditable='true']",
  },
} satisfies Record<string, { provider: ProviderType; path: RegExp; turns: Rule[]; composer: string }>;

export function providerPage(value: string) {
  const url = new URL(value);
  if (url.protocol !== "https:" || url.port || url.username || url.password) return null;
  const hostname = url.hostname === "chat.openai.com" ? "chatgpt.com" : url.hostname;
  const adapter = adapters[hostname as keyof typeof adapters];
  if (!adapter || !Object.hasOwn(adapters, hostname)) return null;
  const reference = adapter.path.exec(url.pathname)?.[1] ?? null;
  return { ...adapter, origin: url.origin, path: url.pathname, reference };
}

export interface VisibleTurn {
  role: "user" | "assistant";
  content: string;
  position: number;
  providerId: string | null;
}

// The browser serializes this function into an isolated extension world on explicit request.
export function readVisibleTurns(origin: string, path: string, rules: Rule[]): VisibleTurn[] {
  if (location.origin !== origin || location.pathname !== path) return [];
  const results: VisibleTurn[] = [];
  const elements = [...document.querySelectorAll<HTMLElement>(rules.map((rule) => rule.selector).join(","))];
  elements.forEach((element, position) => {
    if (results.length >= 20 || element.parentElement?.closest(rules.map((rule) => rule.selector).join(","))) return;
    const rule = rules.find((item) => element.matches(item.selector));
    if (!rule) return;
    const role = rule.role === "attribute" ? element.getAttribute("data-message-author-role") : rule.role;
    if (role !== "user" && role !== "assistant") return;
    const body = (rule.body ? element.querySelector<HTMLElement>(rule.body) : element);
    if (!body || !body.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true })) return;
    const rect = body.getBoundingClientRect();
    if (rect.bottom <= 0 || rect.top >= innerHeight || rect.right <= 0 || rect.left >= innerWidth) return;
    const content = body.innerText.trim().slice(0, 12000);
    if (!content) return;
    const rawId = element.getAttribute("data-message-id") ??
      element.closest("[data-message-id]")?.getAttribute("data-message-id");
    const providerId = rawId && /^[A-Za-z0-9_-]{1,120}$/.test(rawId) ? rawId : null;
    results.push({ role, content, position, providerId });
  });
  return results;
}

// Does not submit a chat or change focus outside the selected, empty composer.
export function insertInComposer(origin: string, path: string, selector: string, text: string): boolean {
  if (location.origin !== origin || location.pathname !== path) return false;
  const composers = [...document.querySelectorAll<HTMLElement>(selector)].filter((node) => node.checkVisibility());
  if (composers.length !== 1) return false;
  const composer = composers[0];
  if (composer instanceof HTMLTextAreaElement) {
    const field = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value");
    if (composer.value.trim() || composer.disabled || composer.readOnly || !field?.set) return false;
    composer.focus();
    field.set.call(composer, text);
    composer.dispatchEvent(new InputEvent("input", { bubbles: true, data: text, inputType: "insertText" }));
    return true;
  }
  if (!composer.isContentEditable || composer.innerText.trim()) return false;
  composer.focus();
  return document.execCommand("insertText", false, text);
}
