const { createHash, randomUUID } = require("node:crypto");
const fs = require("node:fs/promises");
const path = require("node:path");

function createSharedMemoryConnections({ directory, storage, canPersist }) {
  const tokens = new Map();
  const operations = new Map();

  function file(localId) {
    if (typeof localId !== "string" || !/^[A-Za-z0-9_-]{1,100}$/.test(localId)) {
      throw new Error("Choose a desktop project.");
    }
    const key = createHash("sha256").update(localId).digest("hex");
    return path.join(directory(), `memory-connection-${key}.encrypted`);
  }

  function serialize(localId, run) {
    const target = file(localId);
    const previous = operations.get(localId) ?? Promise.resolve();
    const next = previous.catch(() => {}).then(() => run(target));
    operations.set(localId, next);
    return next.finally(() => {
      if (operations.get(localId) === next) operations.delete(localId);
    });
  }

  async function read(localId, target) {
    if (tokens.has(localId)) return tokens.get(localId);
    if (!canPersist()) return null;
    const encrypted = await fs.readFile(target).catch((error) => {
      if (error.code !== "ENOENT") throw error;
      return null;
    });
    if (!encrypted || !(await storage.isAsyncEncryptionAvailable())) return null;
    const { result, isTemporarilyUnavailable } = await storage.decryptStringAsync(encrypted);
    if (isTemporarilyUnavailable) return null;
    tokens.set(localId, result);
    return result;
  }

  return {
    get: (localId) => serialize(localId, (target) => read(localId, target)),
    save: (localId, token) => serialize(localId, async (target) => {
      const persisted = canPersist() && await storage.isAsyncEncryptionAvailable();
      if (persisted) {
        const temporary = `${target}.${randomUUID()}.tmp`;
        try {
          const encrypted = await storage.encryptStringAsync(token);
          await fs.writeFile(temporary, encrypted, { mode: 0o600, flag: "wx" });
          await fs.rename(temporary, target);
        } finally {
          await fs.rm(temporary, { force: true });
        }
      } else {
        await fs.rm(target, { force: true });
      }
      tokens.set(localId, token);
      return persisted;
    }),
    remove: (localId, expected) => serialize(localId, async (target) => {
      if (expected !== undefined && await read(localId, target) !== expected) return;
      await fs.rm(target, { force: true });
      tokens.delete(localId);
    }),
  };
}

module.exports = { createSharedMemoryConnections };
