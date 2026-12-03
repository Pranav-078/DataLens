import { afterEach, describe, expect, it, vi } from "vitest";
import { ErrorCode } from "../src/errors/errorCodes.js";

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.resetModules();
});

function stalledResponse(signal: AbortSignal, contentType: string): Response {
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      signal.addEventListener("abort", () => {
        controller.error(new DOMException("The operation was aborted.", "AbortError"));
      }, { once: true });
    },
  });
  return new Response(body, { status: 200, headers: { "content-type": contentType } });
}

describe("imageProfilerClient response-body timeout", () => {
  it("keeps the timeout active while parsing analysis JSON after headers", async () => {
    vi.useFakeTimers();
    process.env.PROFILER_BASE_URL = "http://image-profiler.test";
    vi.stubGlobal("fetch", vi.fn(async (_url: string, init: RequestInit) =>
      stalledResponse(init.signal as AbortSignal, "application/json")
    ));
    vi.resetModules();
    const { profileImageArchive } = await import("../src/modules/images/imageProfilerClient.js");

    const pending = profileImageArchive(Buffer.from("PK"), "images.zip");
    const assertion = expect(pending).rejects.toMatchObject({ code: ErrorCode.PROFILER_TIMEOUT });
    await vi.advanceTimersByTimeAsync(300_000);
    await assertion;
  });

  it("keeps the timeout active while downloading the cleaned ZIP body", async () => {
    vi.useFakeTimers();
    process.env.PROFILER_BASE_URL = "http://image-profiler.test";
    vi.stubGlobal("fetch", vi.fn(async (_url: string, init: RequestInit) =>
      stalledResponse(init.signal as AbortSignal, "application/zip")
    ));
    vi.resetModules();
    const { cleanImageArchive } = await import("../src/modules/images/imageProfilerClient.js");

    const pending = cleanImageArchive(Buffer.from("PK"), "images.zip", ["duplicate.png"]);
    const assertion = expect(pending).rejects.toMatchObject({ code: ErrorCode.PROFILER_TIMEOUT });
    await vi.advanceTimersByTimeAsync(300_000);
    await assertion;
  });
});
