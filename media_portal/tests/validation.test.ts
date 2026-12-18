import { Readable } from "node:stream";
import { pipeline } from "node:stream/promises";
import { describe, expect, it } from "vitest";
import {
  MAX_FILE_BYTES,
  createSizeGuard,
  safeDownloadName,
  validateUploadLength,
  validateVideoFile,
} from "../src/server/validation";

describe("video upload validation", () => {
  it("accepts supported formats up to the configured per-video cap", () => {
    expect(validateVideoFile("clip.mp4", "video/mp4", MAX_FILE_BYTES)).toBe("video/mp4");
    expect(validateVideoFile("clip.mkv", "application/octet-stream", 1024)).toBe("video/x-matroska");
  });

  it("rejects unsupported, mismatched, and oversized uploads", () => {
    expect(() => validateVideoFile("archive.zip", "application/zip", 100)).toThrow();
    expect(() => validateVideoFile("clip.mp4", "video/webm", 100)).toThrow();
    expect(() => validateVideoFile("clip.mp4", "video/mp4", MAX_FILE_BYTES + 1)).toThrow();
  });

  it("requires the request length to match the reserved size", () => {
    expect(() => validateUploadLength("10", 10)).not.toThrow();
    expect(() => validateUploadLength(undefined, 10)).toThrow("must include its file size");
    expect(() => validateUploadLength("11", 10)).toThrow("does not match");
  });

  it("checks actual streamed bytes rather than trusting Content-Length", async () => {
    await expect(
      pipeline(Readable.from([Buffer.from("abc")]), createSizeGuard(3)),
    ).resolves.toBeUndefined();
    await expect(
      pipeline(Readable.from([Buffer.from("abcd")]), createSizeGuard(3)),
    ).rejects.toThrow("exceeded its reserved size");
    await expect(
      pipeline(Readable.from([Buffer.from("ab")]), createSizeGuard(3)),
    ).rejects.toThrow("did not match its reserved size");
  });

  it("sanitizes filenames used in download headers", () => {
    expect(safeDownloadName('movie"\r\n.mp4')).toBe("movie___.mp4");
  });
});
