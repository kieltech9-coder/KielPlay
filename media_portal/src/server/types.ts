import type { Readable } from "node:stream";

export type VideoStatus = "uploading" | "pending" | "approved" | "rejected" | "failed";

export interface PortalVideo {
  id: string;
  owner_uid: string;
  title: string;
  file_name: string;
  mime_type: string;
  size_bytes: number;
  status: VideoStatus;
  created_at: number;
  megaNodeId?: string;
}

export interface MegaStorage {
  availableBytes(): Promise<number>;
  upload(name: string, size: number, input: Readable): Promise<string>;
  download(nodeId: string): Promise<Readable>;
  delete(nodeId: string): Promise<void>;
}
