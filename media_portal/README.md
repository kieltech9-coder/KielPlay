# KielPlay Community portal

The portal frontend is a static Firebase Hosting site. Firebase Authentication handles accounts, Firestore stores video metadata and quota counters, and a separate Node.js API uses the unofficial `megajs` library to stream files to and from a dedicated MEGA account.

The MEGA integration is experimental and unsupported by MEGA as a JavaScript SDK. Keep MEGA credentials only in the API server's secret environment, never in the browser or repository. Do not rely on this setup for irreplaceable files.

## Features

- Firebase email/password accounts with required email verification.
- Completed uploads are automatically published to the community library for verified members; there is no owner approval queue.
- Verified users can download published videos through short-lived, one-use API links.
- Uploaders must confirm they have permission to share each video; the owner can delete videos.
- Videos are streamed through the Node API to MEGA; request lengths are checked on both the declared and actual stream, and reservations check MEGA's reported free space.
- Limits: 1 GiB per video, 2 GiB reserved per account, 18,000,000,000 bytes (18 GB) reserved across the site. This leaves roughly 2 GB of headroom on a MEGA account advertised with 20 GB; uploads also check MEGA's reported free space.
- Only MP4, WebM, MOV, M4V, MKV, and AVI files are accepted.
- Uploaders must confirm they have permission to share the video.

## Free-tier architecture and limitations

- Firebase Spark currently includes no-cost Authentication, Firestore quota, and static Hosting quota. Firestore's free quota is 1 GiB, 50,000 reads/day, 20,000 writes/day, and 10 GiB/month outbound. Firebase Hosting has its own monthly data-transfer cap. Check current provider quotas before launch.
- The API is intended for a free Render web service. Render free services spin down after inactivity, have ephemeral local filesystems and monthly bandwidth/build limits, and Render warns that unusually high outbound traffic to external storage can suspend a free service. The API may take about a minute to wake. This is a prototype, not reliable production hosting.
- The 1 GB maximum is an application-side bound, not a promise the free API host will accept a 1 GB request. Test small videos first. Large transfers may time out, hit provider limits, or exhaust MEGA transfer quota.
- MEGA free-account storage/transfer allowance can change. The 18 GB application cap is a reservation limit, not a guarantee of MEGA capacity or upload/download bandwidth. Review MEGA's current Terms of Service and your account quota. You are responsible for rights and takedown requests for shared videos.
- The MEGA API server requires account credentials. Use a separate account only for this experiment, choose a unique password, and never reuse a personal MEGA password. The owner is responsible for all files and access shared through that account.

## Firebase setup

1. Create a Firebase project. In Authentication, enable Email/Password and configure verification emails.
2. In Authentication settings, authorize `localhost` for local development.
3. Add a Firebase web app in Project settings → General. Copy its API key, Auth domain, Project ID, and App ID.
4. Create the default Cloud Firestore database. Leave client access denied by deploying the included rules.
5. Create a dedicated Google Cloud service account for the API, grant it the **Cloud Datastore User** role for Firestore access, then create a private JSON key. Keep it secret; do not commit or paste it into chat. The API only verifies Firebase ID tokens; it does not create or administer Firebase Auth users.
6. Copy `.env.example` to `.env.local` and fill the four `VITE_FIREBASE_*` values.
7. Copy `.env.server.example` to `.env.server` and fill `FIREBASE_PROJECT_ID`, `GOOGLE_APPLICATION_CREDENTIALS`, `OWNER_UID`, and the MEGA account credentials. Set `GOOGLE_APPLICATION_CREDENTIALS` to the downloaded JSON key's full path. Keep that key outside the project folder and never commit `.env.server`.
8. Create `.firebaserc` with your Firebase project ID:

   ```json
   {
     "projects": {
       "default": "your-project-id"
     }
   }
   ```

## Local development

Install Node.js 24 or newer. From this folder, run `npm install`.

In one PowerShell terminal:

```powershell
Set-Location 'C:\path\to\Video downloader\media_portal'
npm run api:dev
```

In a second terminal:

```powershell
Set-Location 'C:\path\to\Video downloader\media_portal'
npm run dev
```

Open the Vite URL shown in the terminal. The Vite development proxy sends `/api` to `http://127.0.0.1:3001`. Register an account, verify its email, then copy its UID from Firebase Authentication → Users into `OWNER_UID` in `.env.server`; restart the API to enable owner delete controls. On API startup, any videos previously awaiting review are automatically published.

## Hosting setup

### Node API on Render

1. Push the project to a GitHub repository.
2. In Render, create a Web Service for the repository. Set **Root Directory** to `media_portal`, **Build Command** to `npm install && npm run build`, and **Start Command** to `npm start`; select the Free instance.
3. Set these environment variables in Render's dashboard: `FIREBASE_PROJECT_ID`, `FIREBASE_SERVICE_ACCOUNT_JSON`, `OWNER_UID`, `MEGA_EMAIL`, `MEGA_PASSWORD`, `WEB_ORIGIN`, and `API_PUBLIC_URL`. For `FIREBASE_SERVICE_ACCOUNT_JSON`, paste the service-account JSON as a single-line secret value; never commit it.
4. Set `WEB_ORIGIN` to the Firebase Hosting origin, for example `https://your-project-id.web.app`, and `API_PUBLIC_URL` to the Render service origin, for example `https://your-service.onrender.com`.
5. Deploy and wait for `https://your-service.onrender.com/api/health` to return `{"status":"ok"}`. The first request after a free service has slept may take a while.

### Static site on Firebase Hosting

1. Install/use Firebase CLI and run `firebase login`.
2. Set `VITE_API_BASE_URL` to the Render API origin for the production build. In PowerShell:

   ```powershell
   $env:VITE_API_BASE_URL = 'https://your-service.onrender.com'
   npm run build
   npx firebase deploy --only firestore:rules,hosting
   ```

3. Ensure the Firebase Hosting origin in `WEB_ORIGIN` exactly matches the deployed site origin. Add the Hosting domain to Firebase Authentication's authorized domains.

Do not run a remote deploy or add real credentials until you are ready and have confirmed the chosen accounts, quotas, and terms.
