import { afterEach, describe, expect, it, vi } from "vitest";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";

const storage = vi.hoisted(() => ({ root: "" }));
vi.mock("../src/storage/paths.js", () => ({
  rawFilePath: (_projectId: string, _versionId: string, filename: string) =>
    path.join(storage.root, filename),
}));

import { writeUploadedFiles } from "../src/storage/writeUploadedFiles.js";

describe("writeUploadedFiles batch rollback", () => {
  let root = "";

  afterEach(async () => {
    if (root) await fs.rm(root, { recursive: true, force: true });
    root = "";
    storage.root = "";
  });

  it("removes earlier files when a later file in the batch cannot be written", async () => {
    root = await fs.mkdtemp(path.join(os.tmpdir(), "datalens-upload-"));
    storage.root = root;
    // A directory at the second target forces a real filesystem write error.
    await fs.mkdir(path.join(root, "blocked.csv"));

    await expect(writeUploadedFiles("project", "version", [
      { tableName: "first", buffer: Buffer.from("id\n1\n") },
      { tableName: "blocked", buffer: Buffer.from("id\n2\n") },
    ])).rejects.toThrow();

    await expect(fs.access(path.join(root, "first.csv"))).rejects.toMatchObject({ code: "ENOENT" });
    // The pre-existing directory is not recursively deleted by rollback.
    await expect(fs.stat(path.join(root, "blocked.csv"))).resolves.toMatchObject({ isDirectory: expect.any(Function) });
  });
});
