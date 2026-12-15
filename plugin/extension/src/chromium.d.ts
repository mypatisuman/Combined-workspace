interface StorageArea {
  get(key: string): Promise<Record<string, unknown>>;
  set(values: Record<string, unknown>): Promise<void>;
  remove(key: string): Promise<void>;
}

declare const chrome: {
  runtime: { id: string };
  storage: { local: StorageArea; session: StorageArea };
  tabs: { query(filter: { active: boolean; currentWindow: boolean }): Promise<{ id?: number; url?: string }[]> };
  permissions: {
    request(filter: { origins: string[] }): Promise<boolean>;
    remove(filter: { origins: string[] }): Promise<boolean>;
  };
  scripting: {
    executeScript<Args extends unknown[], Result>(options: {
      target: { tabId: number },
      func: (...args: Args) => Result,
      args: Args,
    }): Promise<{ result?: Result }[]>;
  };
};
