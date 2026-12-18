import { initializeApp } from "firebase/app";
import {
  createUserWithEmailAndPassword,
  getAuth,
  sendEmailVerification,
  signInWithEmailAndPassword,
  signOut,
  type User,
} from "firebase/auth";

const config = {
  apiKey: import.meta.env.VITE_FIREBASE_API_KEY,
  authDomain: import.meta.env.VITE_FIREBASE_AUTH_DOMAIN,
  projectId: import.meta.env.VITE_FIREBASE_PROJECT_ID,
  appId: import.meta.env.VITE_FIREBASE_APP_ID,
};

const configured = Object.values(config).every(
  (value) => typeof value === "string" && value.length > 0 && !value.startsWith("replace-") && !value.startsWith("your-"),
);
const auth = configured ? getAuth(initializeApp(config)) : null;

export function firebaseReady(): boolean {
  return auth !== null;
}

export async function register(email: string, password: string): Promise<void> {
  if (!auth) throw new Error("Firebase is not configured. Copy .env.example to .env.local and add your Firebase web app settings.");
  const credentials = await createUserWithEmailAndPassword(auth, email, password);
  await sendEmailVerification(credentials.user);
}

export async function login(email: string, password: string): Promise<void> {
  if (!auth) throw new Error("Firebase is not configured. Copy .env.example to .env.local and add your Firebase web app settings.");
  await signInWithEmailAndPassword(auth, email, password);
}

export async function logout(): Promise<void> {
  if (auth) await signOut(auth);
}

export function currentUser(): User | null {
  return auth?.currentUser ?? null;
}

export function subscribeToAuth(callback: (user: User | null) => void): void {
  if (auth) {
    auth.onAuthStateChanged(callback);
  } else {
    callback(null);
  }
}
