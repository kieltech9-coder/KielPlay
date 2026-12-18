import { Storage } from "megajs";
import { type Readable, type Writable } from "node:stream";
import { pipeline } from "node:stream/promises";
import type { MegaStorage } from "./types";

interface MegaUploadedFile {
  nodeId?: string;
}

type MegaUploadStream = Writable & {
  complete: Promise<MegaUploadedFile>;
};

function isMegaUploadStream(value: unknown): value is MegaUploadStream {
  if (!value || typeof value !== "object") return false;
  const stream = value as Record<string, unknown>;
  return (
    typeof stream.write === "function" &&
    typeof stream.end === "function" &&
    typeof stream.on === "function" &&
    typeof stream.once === "function" &&
    stream.complete instanceof Promise
  );
}

let storagePromise: Promise<Storage> | undefined;

async function getStorage(): Promise<Storage> {
  if (!storagePromise) {
    const email = process.env.MEGA_EMAIL;
    const password = process.env.MEGA_PASSWORD;
    if (!email || !password) {
      throw new Error("MEGA_EMAIL and MEGA_PASSWORD must be configured.");
    }
    storagePromise = new Storage({
      email,
      password,
      keepalive: false,
    }).ready;
  }
  try {
    return await storagePromise;
  } catch (error) {
    storagePromise = undefined;
    throw error;
  }
}

export const megaStorage: MegaStorage = {
  async availableBytes() {
    const storage = await getStorage();
    const account = await storage.getAccountInfo();
    return Math.max(0, account.spaceTotal - account.spaceUsed);
  },

  async upload(name, size, input) {
    const storage = await getStorage();
    const outputValue: unknown = storage.upload({ name, size });
    if (!isMegaUploadStream(outputValue)) {
      throw new Error("MEGA returned an incompatible upload stream.");
    }
    const output = outputValue;
    const complete = output.complete;
    await Promise.all([pipeline(input, output), complete]);
    const file = await complete;
    if (!file.nodeId) {
      throw new Error("MEGA completed the upload without returning a file handle.");
    }
    return file.nodeId;
  },

  async delete(nodeId) {
    const storage = await getStorage();
    const file = storage.files[nodeId];
    if (!file) {
      throw new Error("The MEGA file was not found in the account's loaded file list.");
    }
    await file.delete(true);
  },

  async download(nodeId) {
    const storage = await getStorage();
    const file = storage.files[nodeId];
    if (!file) throw new Error("The MEGA file was not found in the account.");
    return file.download({});
  },
};
