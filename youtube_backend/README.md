# KielPlay media search backend (Cloudflare)

KielPlay uses a Cloudflare Worker for YouTube search and KinoCheck trending
trailers. API keys are stored as Worker secrets and never shipped in the
desktop app. A D1 database caches successful YouTube searches for five minutes
and KinoCheck pages and Pixabay video searches for 24 hours, and enforces a
shared cap of 80 uncached YouTube searches per UTC day. Cloudflare rate-limit
bindings protect each public endpoint by client IP.
The Worker also looks up YouTube and KinoCheck trailer durations with YouTube's
`videos.list` API; this adds one low-cost details request per uncached result
page or search. Existing cached KinoCheck pages missing durations are enriched
once and then stored with the duration data.

YouTube playback continues to use the official embedded player. YouTube results
remain non-downloadable.
KinoCheck results are official YouTube trailers; the Worker only proxies the
fixed trending endpoint and caches at most 20 pages per day.
Pixabay results use a fixed first page of four videos per search and are
cached for 24 hours, as required by Pixabay's API guidance.

## What this service uses

- Cloudflare Workers Free plan for the endpoint.
- One D1 database for the shared daily counter and short-lived search cache.
- A `workers.dev` address; no custom domain is required.
- A Worker secret named `YOUTUBE_API_KEY`.
- An optional Worker secret named `KINOCHECK_API_KEY`. Without it, KinoCheck's
  documented unauthenticated daily quota applies.
- A Worker secret named `PIXABAY_API_KEY`, required for Pixabay video searches.

The free plan has usage limits and no production uptime guarantee. Check
Cloudflare's current [Workers pricing](https://developers.cloudflare.com/workers/platform/pricing/),
[Workers limits](https://developers.cloudflare.com/workers/platform/limits/),
and [D1 pricing](https://developers.cloudflare.com/d1/platform/pricing/).

## Deploy for the first time

Run PowerShell from `youtube_backend\cloudflare`:

```powershell
npm install
npx wrangler login
npx wrangler d1 create kielplay-youtube
```

The D1 command prints a database ID. Replace
`REPLACE_WITH_D1_DATABASE_ID` in `wrangler.toml` with that ID.

Apply all pending D1 migrations and deploy the Worker:

```powershell
npx wrangler d1 migrations apply kielplay-youtube --remote
npx wrangler deploy
```

In the Cloudflare dashboard, open **Workers & Pages** >
**kielplay-youtube-search** > **Settings** > **Variables and Secrets** and add
the provider keys as **Secrets**. Alternatively, run these commands and enter
each value at the private terminal prompt:

```powershell
npx wrangler secret put YOUTUBE_API_KEY
npx wrangler secret put KINOCHECK_API_KEY
npx wrangler secret put PIXABAY_API_KEY
```

`KINOCHECK_API_KEY` is optional, but set it here to use the registered key
without exposing it in the desktop app. Do not paste keys in chat, source files,
or `wrangler.toml`. Pixabay searches return HTTP 503 until
`PIXABAY_API_KEY` is configured. Restrict the Google Cloud key to YouTube Data
API v3.

The deployment prints a URL similar to:

```text
https://kielplay-youtube-search.<your-workers-subdomain>.workers.dev
```

The search endpoint is that URL followed by `/youtube/search`. Test it with a
normal query:

```powershell
Invoke-RestMethod `
  -Uri "https://kielplay-youtube-search.<your-workers-subdomain>.workers.dev/youtube/search?q=music&limit=5"
```

The first request for a query may call YouTube; identical searches are cached
for five minutes. Requests beyond the shared daily cap receive HTTP 429.
KinoCheck uses the same Worker origin at
`/kinocheck/trailers/trending?page=1`; page numbers are limited to 1-20, and
each upstream page is cached in D1 for 24 hours.
Pixabay search uses `/pixabay/videos/search?q=nature`; the Worker fixes the
upstream request to the first page of four safe-search results and caches by
normalized query for 24 hours.

The endpoint currently deployed for KielPlay is:

```text
https://kielplay-youtube-search.kieltech75.workers.dev/youtube/search
```

KielPlay's KinoCheck proxy endpoint is:

```text
https://kielplay-youtube-search.kieltech75.workers.dev/kinocheck/trailers/trending
```

KielPlay's Pixabay proxy endpoint is:

```text
https://kielplay-youtube-search.kieltech75.workers.dev/pixabay/videos/search
```

## Connect KielPlay

KielPlay is configured with the endpoint above by default. To test against a
different Worker, override it in the current PowerShell session:

```powershell
$env:KIELPLAY_YOUTUBE_SEARCH_URL = "https://kielplay-youtube-search.<your-workers-subdomain>.workers.dev/youtube/search"
python ..\..\app.py
```

For a Store build using a different Worker, update the YouTube, KinoCheck, and
Pixabay endpoint defaults in `app.py` before packaging. The app code must not
contain provider API keys or any backend secret.

## Update after code changes

From `youtube_backend\cloudflare`:

```powershell
npx wrangler d1 migrations apply kielplay-youtube --remote
npm test
npx wrangler deploy
```

Provider keys are changed separately with `npx wrangler secret put`; they are
not part of deployment files.
