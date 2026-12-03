import { beforeEach, describe, expect, it, vi } from "vitest";
import request from "supertest";

const imageMocks = vi.hoisted(() => ({
  profileImageArchive: vi.fn(),
  cleanImageArchive: vi.fn(),
}));

vi.mock("../src/modules/images/imageProfilerClient.js", () => imageMocks);

import { createApp } from "../src/app.js";

const validZipHeader = Buffer.from([0x50, 0x4b, 0x03, 0x04]);

const analysis = {
  status: "analyzed",
  image_count: 2,
  valid_image_count: 2,
  corrupted_image_count: 0,
  exact_duplicate_count: 1,
  issue_count: 2,
  issue_counts: { exact_duplicate: 2 },
  assets: [],
  exact_duplicate_groups: [{
    sha256: "abc",
    files: [
      { filename: "a.png", size_bytes: 100 },
      { filename: "b.png", size_bytes: 100 },
    ],
    count: 2,
    redundant_count: 1,
    recommended_keep: "a.png",
  }],
  issues: [],
  visually_similar_pairs: [],
  settings: {},
  notes: [],
};

describe("image archive routes", () => {
  beforeEach(() => {
    imageMocks.profileImageArchive.mockReset().mockResolvedValue(analysis);
    imageMocks.cleanImageArchive.mockReset().mockResolvedValue(Buffer.from("PK cleaned"));
  });

  it("analyzes one ZIP archive through the Node API", async () => {
    const app = createApp();
    const response = await request(app)
      .post("/images/analyze")
      .attach("archive", validZipHeader, "images.zip");

    expect(response.status).toBe(200);
    expect(response.body).toMatchObject({
      status: "analyzed",
      image_count: 2,
      exact_duplicate_count: 1,
    });
    expect(imageMocks.profileImageArchive).toHaveBeenCalledWith(validZipHeader, "images.zip");
  });

  it("returns a cleaned ZIP after validating the selected duplicate paths", async () => {
    const app = createApp();
    const response = await request(app)
      .post("/images/clean")
      .field("removePaths", JSON.stringify(["b.png"]))
      .attach("archive", validZipHeader, "images.zip")
      .buffer(true)
      .parse((stream, callback) => {
        const chunks: Buffer[] = [];
        stream.on("data", (chunk: Buffer) => chunks.push(Buffer.from(chunk)));
        stream.on("end", () => callback(null, Buffer.concat(chunks)));
      });

    expect(response.status).toBe(200);
    expect(response.headers["content-type"]).toContain("application/zip");
    expect(response.headers["content-disposition"]).toContain("datalens-cleaned-images.zip");
    expect(response.body).toEqual(Buffer.from("PK cleaned"));
    expect(imageMocks.cleanImageArchive).toHaveBeenCalledWith(
      validZipHeader,
      "images.zip",
      ["b.png"]
    );
  });

  it("rejects an invalid archive signature before calling Python", async () => {
    const app = createApp();
    const response = await request(app)
      .post("/images/analyze")
      .attach("archive", Buffer.from("not a zip"), "images.zip");

    expect(response.status).toBe(422);
    expect(imageMocks.profileImageArchive).not.toHaveBeenCalled();
  });

  it("rejects a non-ZIP filename", async () => {
    const app = createApp();
    const response = await request(app)
      .post("/images/analyze")
      .attach("archive", validZipHeader, "images.png");

    expect(response.status).toBe(422);
    expect(imageMocks.profileImageArchive).not.toHaveBeenCalled();
  });

  it("rejects a cleaning request without a removal selection", async () => {
    const app = createApp();
    const response = await request(app)
      .post("/images/clean")
      .attach("archive", validZipHeader, "images.zip");

    expect(response.status).toBe(422);
    expect(imageMocks.cleanImageArchive).not.toHaveBeenCalled();
  });

  it("rejects duplicate path values in the cleaning selection", async () => {
    const app = createApp();
    const response = await request(app)
      .post("/images/clean")
      .field("removePaths", JSON.stringify(["b.png", "b.png"]))
      .attach("archive", validZipHeader, "images.zip");

    expect(response.status).toBe(422);
    expect(imageMocks.cleanImageArchive).not.toHaveBeenCalled();
  });
});
