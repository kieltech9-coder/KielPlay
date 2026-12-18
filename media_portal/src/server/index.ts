import { randomBytes } from "node:crypto";
import { pipeline } from "node:stream";
import { promisify } from "node:util";
import express, { type NextFunction, type Request, type Response } from "express";
import { applicationDefault, cert, getApps, initializeApp } from "firebase-admin/app";
import { getAuth } from "firebase-admin/auth";
import { getFirestore } from "firebase-admin/firestore";
import { megaStorage } from "./mega";
import type { PortalVideo } from "./types";
import {
  ACCOUNT_QUOTA_BYTES,
  createSizeGuard,
  HttpError,
  SITE_QUOTA_BYTES,
  safeDownloadName,
  validateUploadLength,
  validateVideoFile,
} from "./validation";

const streamPipeline = promisify(pipeline);

function initializeFirebase() {
  const projectId = process.env.FIREBASE_PROJECT_ID;
  if (!projectId) throw new Error("FIREBASE_PROJECT_ID must be configured.");
  if (getApps().length > 0) return getApps()[0];

  const serviceAccount = process.env.FIREBASE_SERVICE_ACCOUNT_JSON;
  if (serviceAccount) {
    let credentials: Record<string, unknown>;
    try {
      credentials = JSON.parse(serviceAccount) as Record<string, unknown>;
    } catch {
      throw new Error(
        "FIREBASE_SERVICE_ACCOUNT_JSON is invalid. Use one-line JSON, or remove it and set GOOGLE_APPLICATION_CREDENTIALS to the service-account JSON file path.",
      );
    }
    return initializeApp({ credential: cert(credentials), projectId });
  }
  return initializeApp({ credential: applicationDefault(), projectId });
}

const firebaseApp = initializeFirebase();
const auth = getAuth(firebaseApp);
const db = getFirestore(firebaseApp);
const videos = db.collection("videos");
const siteQuota = db.collection("portalQuotas").doc("site");
const userQuotas = db.collection("portalUserQuotas");
const downloadTokens = db.collection("portalDownloadTokens");
const app = express();

interface UserIdentity {
  uid: string;
  emailVerified: boolean;
}

function sendError(error: unknown, _request: Request, response: Response, _next: NextFunction): void {
  if (response.headersSent) {
    response.destroy(error instanceof Error ? error : undefined);
    return;
  }
  if (error instanceof HttpError) {
    response.status(error.status).json({ error: error.message });
    return;
  }
  console.error("Community API request failed", error);
  response.status(500).json({ error: "The request could not be completed." });
}

function allowedOrigins(): Set<string> {
  return new Set(
    (process.env.WEB_ORIGIN ?? "http://localhost:5173")
      .split(",")
      .map((origin) => origin.trim())
      .filter(Boolean),
  );
}

app.disable("x-powered-by");
app.use((request, response, next) => {
  const origin = request.get("origin");
  if (origin && allowedOrigins().has(origin)) {
    response.setHeader("Access-Control-Allow-Origin", origin);
    response.setHeader("Vary", "Origin");
    response.setHeader("Access-Control-Allow-Headers", "Authorization, Content-Type");
    response.setHeader("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS");
  }
  if (request.method === "OPTIONS") {
    response.sendStatus(origin && !allowedOrigins().has(origin) ? 403 : 204);
    return;
  }
  next();
});
app.use(express.json({ limit: "16kb" }));

async function authenticate(request: Request, _response: Response, next: NextFunction) {
  const match = /^Bearer\s+(.+)$/i.exec(request.get("authorization") ?? "");
  if (!match) {
    next(new HttpError(401, "Sign in to continue."));
    return;
  }
  try {
    const token = await auth.verifyIdToken(match[1]);
    const identity: UserIdentity = {
      uid: token.uid,
      emailVerified: token.email_verified === true,
    };
    responseUser.set(request, identity);
    next();
  } catch {
    next(new HttpError(401, "Your sign-in has expired. Sign in again."));
  }
}

const responseUser = new WeakMap<Request, UserIdentity>();

function requireUser(request: Request): UserIdentity {
  const user = responseUser.get(request);
  if (!user) throw new HttpError(401, "Sign in to continue.");
  return user;
}

function requireVerified(request: Request): UserIdentity {
  const user = requireUser(request);
  if (!user.emailVerified) {
    throw new HttpError(403, "Verify your email address before using the video library.");
  }
  return user;
}

function isOwner(user: UserIdentity): boolean {
  return Boolean(process.env.OWNER_UID) && user.uid === process.env.OWNER_UID;
}

function videoFromSnapshot(
  snapshot: FirebaseFirestore.DocumentSnapshot,
): PortalVideo | undefined {
  if (!snapshot.exists) return undefined;
  return { id: snapshot.id, ...(snapshot.data() as Omit<PortalVideo, "id">) };
}

function publicVideo(video: PortalVideo): Omit<PortalVideo, "megaNodeId"> {
  const { megaNodeId: _megaNodeId, ...result } = video;
  return result;
}

async function reserveQuota(video: PortalVideo, megaAvailableBytes: number): Promise<void> {
  const videoRef = videos.doc(video.id);
  const userQuotaRef = userQuotas.doc(video.owner_uid);
  await db.runTransaction(async (transaction) => {
    const [existing, account, site] = await Promise.all([
      transaction.get(videoRef),
      transaction.get(userQuotaRef),
      transaction.get(siteQuota),
    ]);
    if (existing.exists) throw new HttpError(409, "This upload has already been reserved.");
    const accountBytes = Number(account.get("reservedBytes") ?? 0);
    const siteBytes = Number(site.get("reservedBytes") ?? 0);
    if (accountBytes + video.size_bytes > ACCOUNT_QUOTA_BYTES) {
      throw new HttpError(413, "This account has reached its 2 GB storage limit.");
    }
    if (siteBytes + video.size_bytes > SITE_QUOTA_BYTES) {
      throw new HttpError(507, "The community has reached its storage limit.");
    }
    if (siteBytes + video.size_bytes > megaAvailableBytes) {
      throw new HttpError(507, "The MEGA account does not have enough available storage for this video.");
    }
    transaction.set(videoRef, { ...video, quotaReserved: true });
    transaction.set(userQuotaRef, { reservedBytes: accountBytes + video.size_bytes });
    transaction.set(siteQuota, { reservedBytes: siteBytes + video.size_bytes });
  });
}

async function releaseQuotaAndDelete(videoId: string): Promise<PortalVideo | undefined> {
  const videoRef = videos.doc(videoId);
  return db.runTransaction(async (transaction) => {
    const snapshot = await transaction.get(videoRef);
    const video = videoFromSnapshot(snapshot);
    if (!video) return undefined;
    if (snapshot.get("quotaReserved") === true) {
      const userQuotaRef = userQuotas.doc(video.owner_uid);
      const [account, site] = await Promise.all([
        transaction.get(userQuotaRef),
        transaction.get(siteQuota),
      ]);
      transaction.set(userQuotaRef, {
        reservedBytes: Math.max(0, Number(account.get("reservedBytes") ?? 0) - video.size_bytes),
      });
      transaction.set(siteQuota, {
        reservedBytes: Math.max(0, Number(site.get("reservedBytes") ?? 0) - video.size_bytes),
      });
    }
    transaction.delete(videoRef);
    return video;
  });
}

async function markUploadFailed(videoId: string): Promise<void> {
  const videoRef = videos.doc(videoId);
  await db.runTransaction(async (transaction) => {
    const snapshot = await transaction.get(videoRef);
    if (!snapshot.exists || snapshot.get("status") !== "uploading") return;
    const video = videoFromSnapshot(snapshot);
    if (!video) return;
    if (snapshot.get("quotaReserved") === true) {
      const userQuotaRef = userQuotas.doc(video.owner_uid);
      const [account, site] = await Promise.all([
        transaction.get(userQuotaRef),
        transaction.get(siteQuota),
      ]);
      transaction.set(userQuotaRef, {
        reservedBytes: Math.max(0, Number(account.get("reservedBytes") ?? 0) - video.size_bytes),
      });
      transaction.set(siteQuota, {
        reservedBytes: Math.max(0, Number(site.get("reservedBytes") ?? 0) - video.size_bytes),
      });
    }
    transaction.update(videoRef, { status: "failed", quotaReserved: false });
  });
}

function requireVideoId(value: string): string {
  if (!/^[0-9a-f-]{36}$/i.test(value)) throw new HttpError(400, "Invalid video ID.");
  return value;
}

async function publishPendingVideos(): Promise<number> {
  let published = 0;
  while (true) {
    const pending = await videos.where("status", "==", "pending").limit(450).get();
    if (pending.empty) return published;
    const batch = db.batch();
    const updatedAt = Math.floor(Date.now() / 1000);
    for (const document of pending.docs) {
      batch.update(document.ref, { status: "approved", updated_at: updatedAt });
    }
    await batch.commit();
    published += pending.size;
  }
}

app.get("/api/health", (_request, response) => {
  response.json({ status: "ok" });
});

app.get("/api/me", authenticate, (request, response) => {
  const user = requireUser(request);
  response.json({
    uid: user.uid,
    emailVerified: user.emailVerified,
    isOwner: isOwner(user),
  });
});

app.get("/api/videos", authenticate, async (request, response) => {
  const user = requireVerified(request);
  const owner = isOwner(user);
  let documents: FirebaseFirestore.QueryDocumentSnapshot[];
  if (owner) {
    documents = (await videos.orderBy("created_at", "desc").limit(100).get()).docs;
  } else {
    const [approved, owned] = await Promise.all([
      videos.where("status", "==", "approved").limit(100).get(),
      videos.where("owner_uid", "==", user.uid).limit(100).get(),
    ]);
    documents = [
      ...new Map(
        [...approved.docs, ...owned.docs].map((document) => [document.id, document] as const),
      ).values(),
    ];
  }
  const list = documents
    .map(videoFromSnapshot)
    .filter((video): video is PortalVideo => Boolean(video))
    .sort((left, right) => right.created_at - left.created_at)
    .slice(0, 100)
    .map(publicVideo);
  response.json({ videos: list, isOwner: owner });
});

app.post("/api/videos", authenticate, async (request, response) => {
  const user = requireVerified(request);
  const title = typeof request.body.title === "string" ? request.body.title.trim() : "";
  const fileName = typeof request.body.fileName === "string" ? request.body.fileName.trim() : "";
  const mimeType = typeof request.body.mimeType === "string" ? request.body.mimeType : "";
  const sizeBytes = typeof request.body.sizeBytes === "number" ? request.body.sizeBytes : NaN;
  if (title.length < 1 || title.length > 100) {
    throw new HttpError(400, "The video title must be between 1 and 100 characters.");
  }
  if (!fileName || fileName.length > 255 || /[\u0000-\u001f\u007f]/.test(fileName)) {
    throw new HttpError(400, "Choose a valid video file name.");
  }
  if (request.body.rightsConfirmed !== true) {
    throw new HttpError(400, "Confirm that you have permission to share this video.");
  }
  const id = randomBytes(18).toString("hex");
  const video: PortalVideo = {
    id,
    owner_uid: user.uid,
    title,
    file_name: fileName,
    mime_type: validateVideoFile(fileName, mimeType, sizeBytes),
    size_bytes: sizeBytes,
    status: "uploading",
    created_at: Math.floor(Date.now() / 1000),
  };
  const megaAvailableBytes = await megaStorage.availableBytes();
  await reserveQuota(video, megaAvailableBytes);
  response.status(201).json({ videoId: id });
});

app.put("/api/videos/:id/upload", authenticate, async (request, response) => {
  const user = requireVerified(request);
  const videoId = requireVideoId(request.params.id);
  const videoRef = videos.doc(videoId);
  const snapshot = await videoRef.get();
  const video = videoFromSnapshot(snapshot);
  if (!video || video.owner_uid !== user.uid) throw new HttpError(404, "Video not found.");
  if (video.status !== "uploading") throw new HttpError(409, "This video is not accepting an upload.");

  validateUploadLength(request.get("content-length"), video.size_bytes);
  let nodeId: string | undefined;
  try {
    nodeId = await megaStorage.upload(
      video.file_name,
      video.size_bytes,
      request.pipe(createSizeGuard(video.size_bytes)),
    );
    const updated = await db.runTransaction(async (transaction) => {
      const latest = await transaction.get(videoRef);
      if (!latest.exists || latest.get("status") !== "uploading") return false;
      transaction.update(videoRef, {
        status: "approved",
        megaNodeId: nodeId,
        updated_at: Math.floor(Date.now() / 1000),
      });
      return true;
    });
    if (!updated) {
      await megaStorage.delete(nodeId);
      throw new HttpError(409, "The upload was cancelled before it completed.");
    }
    response.json({ status: "approved" });
  } catch (error) {
    await markUploadFailed(videoId);
    if (nodeId) {
      try {
        await megaStorage.delete(nodeId);
      } catch (cleanupError) {
        console.error("Could not remove a failed MEGA upload", cleanupError);
      }
    }
    throw error;
  }
});

app.delete("/api/videos/:id", authenticate, async (request, response) => {
  const user = requireVerified(request);
  const videoId = requireVideoId(request.params.id);
  const video = videoFromSnapshot(await videos.doc(videoId).get());
  if (!video || (video.owner_uid !== user.uid && !isOwner(user))) {
    throw new HttpError(404, "Video not found.");
  }
  if (video.megaNodeId) await megaStorage.delete(video.megaNodeId);
  await releaseQuotaAndDelete(videoId);
  response.json({ deleted: true });
});

app.get("/api/videos/:id/download", authenticate, async (request, response) => {
  requireVerified(request);
  const videoId = requireVideoId(request.params.id);
  const video = videoFromSnapshot(await videos.doc(videoId).get());
  if (!video || video.status !== "approved" || !video.megaNodeId) {
    throw new HttpError(404, "Approved video not found.");
  }
  const token = randomBytes(32).toString("base64url");
  await downloadTokens.doc(token).set({
    videoId,
    expiresAt: Date.now() + 5 * 60 * 1000,
  });
  const baseUrl = process.env.API_PUBLIC_URL?.replace(/\/+$/, "");
  if (!baseUrl) throw new Error("API_PUBLIC_URL must be configured.");
  response.json({ url: `${baseUrl}/api/download/${token}`, expiresInSeconds: 300 });
});

app.get("/api/download/:token", async (request, response, next) => {
  const token = request.params.token;
  if (!/^[A-Za-z0-9_-]{40,50}$/.test(token)) {
    next(new HttpError(404, "Download link not found."));
    return;
  }
  try {
    const tokenRef = downloadTokens.doc(token);
    const tokenSnapshot = await tokenRef.get();
    if (!tokenSnapshot.exists || Number(tokenSnapshot.get("expiresAt")) < Date.now()) {
      await tokenRef.delete();
      throw new HttpError(404, "Download link has expired.");
    }
    const videoId = String(tokenSnapshot.get("videoId") ?? "");
    const video = videoFromSnapshot(await videos.doc(videoId).get());
    await tokenRef.delete();
    if (!video || video.status !== "approved" || !video.megaNodeId) {
      throw new HttpError(404, "Approved video not found.");
    }
    response.setHeader("Content-Type", video.mime_type);
    response.setHeader("Content-Length", String(video.size_bytes));
    response.setHeader(
      "Content-Disposition",
      `attachment; filename="${safeDownloadName(video.file_name)}"`,
    );
    const source = await megaStorage.download(video.megaNodeId);
    await streamPipeline(source, response);
  } catch (error) {
    next(error);
  }
});

app.use(sendError);

const port = Number(process.env.PORT ?? 3001);

async function startServer(): Promise<void> {
  const published = await publishPendingVideos();
  if (published > 0) {
    console.log(`Automatically published ${published} previously pending video(s).`);
  }
  app.listen(port, "0.0.0.0", () => {
    console.log(`KielPlay Community API listening on port ${port}`);
  });
}

void startServer().catch(async (error: unknown) => {
  console.error("Could not publish pending videos; the Community API did not start.", error);
  await db.terminate();
  process.exitCode = 1;
});

