import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import { providerPage } from "../dist/adapters/providers.js";

test("identifies native conversations only on supported HTTPS hosts", () => {
  assert.equal(providerPage("https://chatgpt.com/c/chat-id").reference, "chat-id");
  assert.equal(providerPage("https://claude.ai/chat/chat-id").provider, "claude");
  assert.equal(providerPage("https://gemini.google.com/app/chat-id").provider, "gemini");
  for (const url of ["http://chatgpt.com/c/x", "https://chatgpt.com.example.org/c/x", "https://chatgpt.com:444/c/x"]) {
    assert.equal(providerPage(url), null);
  }
});

test("build contains the declared extension popup without persistent page access", async () => {
  const manifest = JSON.parse(await readFile(new URL("../dist/manifest.json", import.meta.url), "utf8"));
  assert.equal(manifest.manifest_version, 3);
  assert.equal(manifest.content_scripts, undefined);
  assert.equal(manifest.host_permissions, undefined);
  const html = await readFile(new URL(`../dist/${manifest.action.default_popup}`, import.meta.url), "utf8");
  assert.match(html, /src="popup\.js"/);
  assert.ok(await readFile(new URL("../dist/popup.js", import.meta.url), "utf8"));
});
