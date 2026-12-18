import type { User } from "firebase/auth";
import {
  currentUser,
  firebaseReady,
  login,
  logout,
  register,
  subscribeToAuth,
} from "./firebase";
import "./style.css";

interface PortalVideo {
  id: string;
  owner_uid: string;
  title: string;
  file_name: string;
  mime_type: string;
  size_bytes: number;
  status: "uploading" | "pending" | "approved" | "rejected" | "failed";
  created_at: number;
}

interface VideoList {
  videos: PortalVideo[];
  isOwner: boolean;
}

let activeUser: User | null = null;
let owner = false;
let notice = "";
let errorMessage = "";
let authBusy = false;
let uploadBusy = false;
const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL ?? "").replace(/\/+$/, "");

function apiUrl(path: string): string {
  return `${API_BASE_URL}${path}`;
}

function escapeHtml(value: string): string {
  return value.replace(/[&<>"']/g, (character) => {
    const entities: Record<string, string> = {
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;",
    };
    return entities[character];
  });
}

function formatBytes(bytes: number): string {
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function formatDate(timestamp: number): string {
  return new Date(timestamp * 1000).toLocaleDateString(undefined, {
    year: "numeric",
    month: "short",
    day: "numeric",
  });
}

async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const user = currentUser();
  if (!user) throw new Error("Sign in to continue.");
  const token = await user.getIdToken();
  const response = await fetch(apiUrl(path), {
    ...init,
    headers: {
      Authorization: `Bearer ${token}`,
      ...(init.body instanceof Blob ? { "Content-Type": "application/octet-stream" } : {}),
      ...(init.body && !(init.body instanceof Blob) ? { "Content-Type": "application/json" } : {}),
      ...init.headers,
    },
  });
  const payload = (await response.json().catch(() => ({}))) as T & { error?: string };
  if (!response.ok) throw new Error(payload.error ?? `Request failed (${response.status}).`);
  return payload;
}

function renderBase(): void {
  const rootElement = document.querySelector<HTMLDivElement>("#app");
  if (!rootElement) throw new Error("The app root element is missing.");
  rootElement.innerHTML = `
    <header class="topbar">
      <a class="brand" href="#" aria-label="KielPlay Community home">
        <span class="brand-mark">K</span>
        <span>KielPlay <b>Community</b></span>
      </a>
      <div id="account-actions" class="account-actions"></div>
    </header>
    <main>
      <section class="hero">
        <div class="eyebrow"><span class="pulse"></span> A library made to be shared</div>
        <h1>Stories belong<br /><span>in good company.</span></h1>
        <p>Share videos you have the right to distribute. Completed uploads are published to the community library automatically.</p>
        <div class="hero-stats"><span><strong>1 GB</strong> max per video</span><i></i><span><strong>Verified</strong> members</span><i></i><span><strong>Auto-published</strong> uploads</span></div>
      </section>
      <div id="feedback" aria-live="polite"></div>
      <section id="workspace"></section>
      <footer><span>KielPlay Community</span><span>Share responsibly. Keep the library thoughtful.</span></footer>
    </main>
    <dialog id="auth-dialog">
      <form method="dialog" class="dialog-close"><button aria-label="Close">×</button></form>
      <div class="eyebrow">YOUR COMMUNITY ACCOUNT</div>
      <h2 id="auth-title">Welcome back</h2>
      <p class="muted" id="auth-description">Sign in to explore the library and share videos.</p>
      <form id="auth-form">
        <label>Email address<input name="email" type="email" autocomplete="email" required maxlength="254" /></label>
        <label>Password<input name="password" type="password" autocomplete="current-password" required minlength="8" /></label>
        <button id="auth-submit" class="button button-primary full" type="submit">Sign in</button>
      </form>
      <p class="switch-auth"><span id="switch-copy">New here?</span> <button id="switch-auth" class="text-button">Create an account</button></p>
      <p class="fineprint">New accounts receive a verification email. Verify your address before uploading or downloading.</p>
    </dialog>
  `;
}

function showFeedback(): void {
  const feedback = document.querySelector<HTMLDivElement>("#feedback");
  if (!feedback) return;
  feedback.innerHTML = errorMessage
    ? `<div class="feedback feedback-error">${escapeHtml(errorMessage)}</div>`
    : notice
      ? `<div class="feedback feedback-success">${escapeHtml(notice)}</div>`
      : "";
}

function videoCard(video: PortalVideo): string {
  const ownVideo = video.owner_uid === activeUser?.uid;
  const statusLabel: Record<PortalVideo["status"], string> = {
    uploading: "Uploading",
    pending: "Being published",
    approved: "Published",
    rejected: "Rejected",
    failed: "Upload failed",
  };
  const actions: string[] = [];
  if (video.status === "approved") {
    actions.push(`<button class="button button-small button-secondary" data-download="${video.id}">Download</button>`);
  }
  if (ownVideo || owner) {
    actions.push(`<button class="button button-small button-quiet" data-delete="${video.id}">Delete</button>`);
  }
  return `
    <article class="video-card">
      <div class="video-art"><span class="play-icon">▶</span><span class="file-tag">${escapeHtml(video.file_name.split(".").pop()?.toUpperCase() ?? "VIDEO")}</span></div>
      <div class="video-details">
        <div class="video-title-line"><h3>${escapeHtml(video.title)}</h3><span class="status status-${video.status}">${statusLabel[video.status]}</span></div>
        <p>${formatBytes(video.size_bytes)} <span class="dot-separator">·</span> Added ${formatDate(video.created_at)}</p>
        <div class="video-actions">${actions.join("")}</div>
      </div>
    </article>
  `;
}

async function renderWorkspace(): Promise<void> {
  const workspace = document.querySelector<HTMLDivElement>("#workspace");
  if (!workspace) return;
  if (!activeUser) {
    owner = false;
    workspace.innerHTML = `
      <section class="welcome-card">
        <div class="welcome-icon">✳</div>
        <div><h2>Find your next favorite.</h2><p>Sign in with a verified email to browse community videos or contribute to the library.</p></div>
        <button class="button button-primary" data-open-auth>Sign in to explore</button>
      </section>
      <div class="section-heading"><div><div class="eyebrow">THE LIBRARY</div><h2>Community picks</h2></div><span class="private-note">Sign in to view community videos</span></div>
    `;
    return;
  }
  if (!activeUser.emailVerified) {
    owner = false;
    workspace.innerHTML = `
      <section class="verification-card">
        <div class="welcome-icon">✉</div><div><h2>One quick step before you join in.</h2>
        <p>We sent a verification link to <strong>${escapeHtml(activeUser.email ?? "your email")}</strong>. Verify it, then refresh your status.</p>
        <button class="button button-secondary" data-refresh-verification>I've verified my email</button></div>
      </section>
    `;
    return;
  }

  try {
    const data = await api<VideoList>("/api/videos");
    owner = data.isOwner;
    const cards = data.videos.map(videoCard).join("");
    workspace.innerHTML = `
      <section class="member-panel">
        <div class="member-copy"><div class="eyebrow">YOUR COMMUNITY</div><h2>Good to have you here.</h2><p>Browse the library, or share a video you’re allowed to distribute.</p></div>
        <div class="member-badge"><span class="badge-check">✓</span> Verified member</div>
      </section>
      <section class="upload-panel">
        <div class="upload-heading"><div><div class="eyebrow">CONTRIBUTE</div><h2>Share a video</h2></div><span class="limit-pill">Up to 1 GB · MP4, WebM, MOV, M4V, MKV, AVI</span></div>
        <form id="upload-form" class="upload-form">
          <label class="field-title">Video title<input name="title" placeholder="Give your video a title" required maxlength="100" /></label>
          <label class="file-picker"><input name="file" type="file" accept=".mp4,.webm,.mov,.m4v,.mkv,.avi,video/*" required /><span class="upload-symbol">↑</span><span><strong>Choose a video to upload</strong><small>Published to verified members when upload completes</small></span><span class="choose-button">Browse files</span></label>
          <label class="rights-check"><input name="rightsConfirmed" type="checkbox" required /><span>I own this video or have permission to share it with this community.</span></label>
          <button class="button button-primary" id="upload-submit" type="submit">Upload video <span>→</span></button>
          <div class="upload-progress" id="upload-progress" hidden><div class="progress-label"><span id="progress-label">Preparing upload</span><span id="progress-percent">0%</span></div><div class="progress-track"><div id="progress-bar"></div></div></div>
        </form>
      </section>
      <section class="library-section">
        <div class="section-heading"><div><div class="eyebrow">${owner ? "OWNER DASHBOARD" : "THE LIBRARY"}</div><h2>${owner ? "Video library" : "Community library"}</h2></div><span class="private-note">Available to verified members</span></div>
        ${cards ? `<div class="video-grid">${cards}</div>` : `<div class="empty-state"><div class="empty-icon">◌</div><h3>The library is warming up.</h3><p>Community videos will appear here. Share one to get things started.</p></div>`}
      </section>
    `;
    attachWorkspaceHandlers();
  } catch (error) {
    errorMessage = error instanceof Error ? error.message : "Could not load the video library.";
    showFeedback();
    workspace.innerHTML = `<div class="empty-state"><h3>We couldn’t load the library.</h3><p>Please try again in a moment.</p><button class="button button-secondary" data-reload>Try again</button></div>`;
    workspace.querySelector("[data-reload]")?.addEventListener("click", () => void renderWorkspace());
  }
}

function attachWorkspaceHandlers(): void {
  document.querySelector<HTMLInputElement>('input[name="file"]')?.addEventListener("change", (event) => {
    const file = (event.currentTarget as HTMLInputElement).files?.[0];
    const title = document.querySelector<HTMLInputElement>('input[name="title"]');
    if (file && title && !title.value) title.value = file.name.replace(/\.[^.]+$/, "");
  });
  document.querySelector<HTMLFormElement>("#upload-form")?.addEventListener("submit", (event) => {
    event.preventDefault();
    void submitUpload(event.currentTarget as HTMLFormElement);
  });
  document.querySelectorAll<HTMLButtonElement>("[data-download]").forEach((button) => {
    button.addEventListener("click", () => void downloadVideo(button.dataset.download ?? ""));
  });
  document.querySelectorAll<HTMLButtonElement>("[data-delete]").forEach((button) => {
    button.addEventListener("click", () => void deleteVideo(button.dataset.delete ?? ""));
  });
}

async function submitUpload(form: HTMLFormElement): Promise<void> {
  if (uploadBusy) return;
  const data = new FormData(form);
  const file = data.get("file");
  if (!(file instanceof File)) return;
  const button = document.querySelector<HTMLButtonElement>("#upload-submit");
  const progress = document.querySelector<HTMLDivElement>("#upload-progress");
  uploadBusy = true;
  if (button) button.disabled = true;
  if (progress) progress.hidden = false;
  const updateProgress = (complete: number, total: number): void => {
    const percent = Math.floor((complete / total) * 100);
    const label = document.querySelector<HTMLSpanElement>("#progress-label");
    const value = document.querySelector<HTMLSpanElement>("#progress-percent");
    const bar = document.querySelector<HTMLDivElement>("#progress-bar");
    if (label) label.textContent = "Uploading video";
    if (value) value.textContent = `${percent}%`;
    if (bar) bar.style.width = `${percent}%`;
  };
  try {
    const reservation = await api<{ videoId: string }>("/api/videos", {
      method: "POST",
      body: JSON.stringify({
        title: data.get("title"),
        fileName: file.name,
        mimeType: file.type || "application/octet-stream",
        sizeBytes: file.size,
        rightsConfirmed: data.get("rightsConfirmed") === "on",
      }),
    });
    await uploadVideoFile(reservation.videoId, file, updateProgress);
    notice = "Upload complete. Your video is now available to verified community members.";
    errorMessage = "";
    showFeedback();
    await renderWorkspace();
  } catch (error) {
    errorMessage = error instanceof Error ? error.message : "The upload could not be completed.";
    notice = "";
    showFeedback();
    await renderWorkspace();
  } finally {
    uploadBusy = false;
    if (button) button.disabled = false;
    if (progress) progress.hidden = true;
  }
}

async function uploadVideoFile(
  videoId: string,
  file: File,
  onProgress: (complete: number, total: number) => void,
): Promise<void> {
  const user = currentUser();
  if (!user) throw new Error("Sign in to continue.");
  const token = await user.getIdToken();
  await new Promise<void>((resolve, reject) => {
    const request = new XMLHttpRequest();
    request.open("PUT", apiUrl(`/api/videos/${videoId}/upload`));
    request.setRequestHeader("Authorization", `Bearer ${token}`);
    request.setRequestHeader("Content-Type", "application/octet-stream");
    request.upload.addEventListener("progress", (event) => {
      if (event.lengthComputable) onProgress(event.loaded, event.total);
    });
    request.addEventListener("load", () => {
      let payload: { error?: string } = {};
      try {
        payload = JSON.parse(request.responseText) as { error?: string };
      } catch {
        reject(new Error("The upload server returned an invalid response."));
        return;
      }
      if (request.status < 200 || request.status >= 300) {
        reject(new Error(payload.error ?? `Upload failed (${request.status}).`));
        return;
      }
      resolve();
    });
    request.addEventListener("error", () => reject(new Error("The upload connection failed.")));
    request.addEventListener("abort", () => reject(new Error("The upload was cancelled.")));
    request.send(file);
  });
}

async function downloadVideo(id: string): Promise<void> {
  try {
    const result = await api<{ url: string }>(`/api/videos/${id}/download`);
    window.location.assign(result.url);
  } catch (error) {
    errorMessage = error instanceof Error ? error.message : "The download could not be started.";
    notice = "";
    showFeedback();
  }
}

async function deleteVideo(id: string): Promise<void> {
  if (!window.confirm("Delete this video? This cannot be undone.")) return;
  try {
    await api(`/api/videos/${id}`, { method: "DELETE" });
    notice = "Video deleted.";
    errorMessage = "";
    showFeedback();
    await renderWorkspace();
  } catch (error) {
    errorMessage = error instanceof Error ? error.message : "Could not delete this video.";
    notice = "";
    showFeedback();
  }
}

function openAuthDialog(): void {
  const dialog = document.querySelector<HTMLDialogElement>("#auth-dialog");
  dialog?.showModal();
}

function setAuthMode(mode: "login" | "register"): void {
  const registering = mode === "register";
  const title = document.querySelector<HTMLHeadingElement>("#auth-title");
  const description = document.querySelector<HTMLParagraphElement>("#auth-description");
  const submit = document.querySelector<HTMLButtonElement>("#auth-submit");
  const switchCopy = document.querySelector<HTMLSpanElement>("#switch-copy");
  const switchButton = document.querySelector<HTMLButtonElement>("#switch-auth");
  const password = document.querySelector<HTMLInputElement>('input[name="password"]');
  if (title) title.textContent = registering ? "Make yourself at home" : "Welcome back";
  if (description) description.textContent = registering ? "Create an account to join the community." : "Sign in to explore the library and share videos.";
  if (submit) submit.textContent = registering ? "Create account" : "Sign in";
  if (switchCopy) switchCopy.textContent = registering ? "Already a member?" : "New here?";
  if (switchButton) switchButton.textContent = registering ? "Sign in" : "Create an account";
  if (password) password.autocomplete = registering ? "new-password" : "current-password";
  document.querySelector<HTMLFormElement>("#auth-form")?.setAttribute("data-mode", mode);
}

function attachBaseHandlers(): void {
  document.querySelectorAll<HTMLButtonElement>("[data-open-auth]").forEach((button) => button.addEventListener("click", openAuthDialog));
  document.querySelector<HTMLFormElement>("#auth-form")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (authBusy) return;
    authBusy = true;
    const form = event.currentTarget as HTMLFormElement;
    const data = new FormData(form);
    const email = String(data.get("email") ?? "").trim();
    const password = String(data.get("password") ?? "");
    const mode = form.dataset.mode ?? "login";
    const submit = document.querySelector<HTMLButtonElement>("#auth-submit");
    if (submit) submit.disabled = true;
    try {
      if (mode === "register") {
        await register(email, password);
        notice = "Account created. Check your inbox for the verification link.";
      } else {
        await login(email, password);
        notice = "";
      }
      errorMessage = "";
      showFeedback();
      document.querySelector<HTMLDialogElement>("#auth-dialog")?.close();
    } catch (error) {
      errorMessage = error instanceof Error ? error.message : "Sign-in failed.";
      notice = "";
      showFeedback();
    } finally {
      authBusy = false;
      if (submit) submit.disabled = false;
    }
  });
  document.querySelector<HTMLButtonElement>("#switch-auth")?.addEventListener("click", () => {
    const form = document.querySelector<HTMLFormElement>("#auth-form");
    setAuthMode(form?.dataset.mode === "register" ? "login" : "register");
  });
  document.querySelector<HTMLButtonElement>("[data-refresh-verification]")?.addEventListener("click", async () => {
    await activeUser?.reload();
    activeUser = currentUser();
    await renderWorkspace();
  });
}

async function refreshHeader(): Promise<void> {
  const actions = document.querySelector<HTMLDivElement>("#account-actions");
  if (!actions) return;
  if (!activeUser) {
    actions.innerHTML = `<button class="button button-quiet" data-header-sign-in>Sign in</button><button class="button button-primary" data-header-register>Join the community</button>`;
    actions.querySelector("[data-header-sign-in]")?.addEventListener("click", () => {
      setAuthMode("login");
      openAuthDialog();
    });
    actions.querySelector("[data-header-register]")?.addEventListener("click", () => {
      setAuthMode("register");
      openAuthDialog();
    });
  } else {
    actions.innerHTML = `<span class="user-email">${escapeHtml(activeUser.email ?? "")}</span><button class="button button-quiet" data-sign-out>Sign out</button>`;
    actions.querySelector("[data-sign-out]")?.addEventListener("click", () => void logout());
  }
}

renderBase();
attachBaseHandlers();
setAuthMode("login");
if (!firebaseReady()) {
  notice = "Add your Firebase web app settings to .env.local to enable accounts.";
  showFeedback();
}
subscribeToAuth((user) => {
  activeUser = user;
  void refreshHeader();
  void renderWorkspace();
});
