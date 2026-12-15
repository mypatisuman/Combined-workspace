const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const os = require("node:os");
const path = require("node:path");
const { test } = require("node:test");
const { createSharedMemoryConnections } = require("./shared-memory-connection.cjs");

async function fixture(t, canPersist = () => true) {
  const directory = await fs.mkdtemp(path.join(os.tmpdir(), "cws-connection-test-"));
  t.after(() => fs.rm(directory, { recursive: true, force: true }));
  const storage = {
    isAsyncEncryptionAvailable: async () => true,
    encryptStringAsync: async (value) => Buffer.from(value, "utf8").reverse(),
    decryptStringAsync: async (data) => ({ result: Buffer.from(data).reverse().toString("utf8") }),
  };
  const open = () => createSharedMemoryConnections({ directory: () => directory, storage, canPersist });
  return { directory, open };
}

test("persists a connection by project and keeps a replacement after the old token fails", async (t) => {
  const { directory, open } = await fixture(t);
  const first = open();
  assert.equal(await first.save("project_a", "older.token"), true);
  const [file] = await fs.readdir(directory);
  assert.match(file, /\.encrypted$/);
  assert.equal((await fs.readFile(path.join(directory, file))).includes("older.token"), false);

  const reopened = open();
  assert.equal(await reopened.get("project_a"), "older.token");
  assert.equal(await reopened.get("project_b"), null);
  await Promise.all([reopened.save("project_a", "newer.token"), reopened.remove("project_a", "older.token")]);
  assert.equal(await open().get("project_a"), "newer.token");
  await reopened.remove("project_a", "newer.token");
  assert.equal(await open().get("project_a"), null);
});

test("uses session memory when protected storage is unavailable", async (t) => {
  const { directory, open } = await fixture(t, () => false);
  const session = open();
  assert.equal(await session.save("project_a", "session.token"), false);
  assert.deepEqual(await fs.readdir(directory), []);
  assert.equal(await session.get("project_a"), "session.token");
  assert.equal(await open().get("project_a"), null);
});
