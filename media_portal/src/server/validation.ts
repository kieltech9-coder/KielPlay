import { Transform } from "node:stream";

export const MAX_FILE_BYTES = 1_073_741_824;
export const ACCOUNT_QUOTA_BYTES = 2_147_483_648;
export const SITE_QUOTA_BYTES = 18_000_000_000;

const ALLOWED_TYPES: Record<string, string> = {
  ".avi": "video/x-msvideo",
  ".m4v": "video/x-m4v",
  ".mkv": "video/x-matroska",
  ".mov": "video/quicktime",
  ".mp4": "video/mp4",
  ".webm": "video/webm",
};

export class HttpError extends Error {
  constructor(
    public readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

export function validateVideoFile(
  fileName: string,
  mimeType: string,
  sizeBytes: number,
): string {
  if (!Number.isSafeInteger(sizeBytes) || sizeBytes <= 0 || sizeBytes > MAX_FILE_BYTES) {
    throw new HttpError(413, "Videos must be between 1 byte and 1 GB.");
  }
  const dot = fileName.lastIndexOf(".");
  const extension = dot >= 0 ? fileName.slice(dot).toLowerCase() : "";
  const allowedMimeType = ALLOWED_TYPES[extension];
  if (!allowedMimeType) {
    throw new HttpError(415, "Choose an MP4, WebM, MOV, M4V, MKV, or AVI video.");
  }
  if (mimeType && mimeType !== "application/octet-stream" && mimeType !== allowedMimeType) {
    throw new HttpError(415, "The selected file type does not match its extension.");
  }
  return allowedMimeType;
}

export function validateUploadLength(contentLength: string | undefined, expectedBytes: number): void {
  if (!contentLength || !/^\d+$/.test(contentLength)) {
    throw new HttpError(411, "The upload request must include its file size.");
  }
  if (Number(contentLength) !== expectedBytes) {
    throw new HttpError(400, "The upload length does not match the reserved file size.");
  }
}

export function createSizeGuard(expectedBytes: number): Transform {
  let receivedBytes = 0;
  return new Transform({
    transform(chunk: Buffer, _encoding, callback) {
      receivedBytes += chunk.byteLength;
      if (receivedBytes > expectedBytes) {
        callback(new HttpError(413, "The uploaded file exceeded its reserved size."));
        return;
      }
      callback(null, chunk);
    },
    flush(callback) {
      if (receivedBytes !== expectedBytes) {
        callback(new HttpError(400, "The uploaded file did not match its reserved size."));
        return;
      }
      callback();
    },
  });
}

export function safeDownloadName(fileName: string): string {
  return fileName
    .replace(/[\u0000-\u001f\u007f"\\]/g, "_")
    .replace(/[^\x20-\x7e]/g, "_");
}

