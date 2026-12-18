import assert from "node:assert/strict";
import test from "node:test";

import worker from "../src/index.js";

class MemoryDatabase {
  constructor({ searches = 0 } = {}) {
    this.searches = searches;
    this.cache = new Map();
    this.kinoCache = new Map();
    this.pixabayCache = new Map();
  }

  prepare(sql) {
    const database = this;
    return {
      values: [],
      bind(...values) {
        this.values = values;
        return this;
      },
      async first() {
        if (
          sql.includes("SELECT")
          && sql.includes("FROM youtube_search_cache")
        ) {
          const [key, now] = this.values;
          const row = database.cache.get(key);
          return row && row.expires_at > now
            ? { payload: row.payload }
            : null;
        }
        if (
          sql.includes("SELECT")
          && sql.includes("FROM kinocheck_trending_cache")
        ) {
          const [page, now] = this.values;
          const row = database.kinoCache.get(page);
          return row && row.expires_at > now
            ? row
            : null;
        }
        if (
          sql.includes("SELECT")
          && sql.includes("FROM pixabay_video_cache")
        ) {
          const [key, now] = this.values;
          const row = database.pixabayCache.get(key);
          return row && row.expires_at > now
            ? row
            : null;
        }
        if (sql.includes("INSERT INTO daily_search_quota")) {
          const [, limit] = this.values;
          if (database.searches >= limit) {
            return null;
          }
          database.searches += 1;
          return { searches: database.searches };
        }
        throw new Error(`Unexpected first() query: ${sql}`);
      },
      async run() {
        if (sql.includes("UPDATE daily_search_quota")) {
          database.searches = Math.max(0, database.searches - 1);
          return {};
        }
        if (sql.includes("DELETE FROM youtube_search_cache")) {
          const [now] = this.values;
          for (const [key, entry] of database.cache.entries()) {
            if (entry.expires_at <= now) {
              database.cache.delete(key);
            }
          }
          return {};
        }
        if (sql.includes("DELETE FROM kinocheck_trending_cache")) {
          if (sql.includes("WHERE page = ?")) {
            database.kinoCache.delete(this.values[0]);
          } else {
            const [now] = this.values;
            for (const [page, entry] of database.kinoCache.entries()) {
              if (entry.expires_at <= now) {
                database.kinoCache.delete(page);
              }
            }
          }
          return {};
        }
        if (sql.includes("DELETE FROM pixabay_video_cache")) {
          if (sql.includes("WHERE cache_key = ?")) {
            database.pixabayCache.delete(this.values[0]);
          } else {
            const [now] = this.values;
            for (const [key, entry] of database.pixabayCache.entries()) {
              if (entry.expires_at <= now) {
                database.pixabayCache.delete(key);
              }
            }
          }
          return {};
        }
        if (sql.includes("INSERT INTO youtube_search_cache")) {
          const [key, expiresAt, payload] = this.values;
          database.cache.set(key, { expires_at: expiresAt, payload });
          return {};
        }
        if (sql.includes("INSERT INTO kinocheck_trending_cache")) {
          const [page, expiresAt, payload] = this.values;
          database.kinoCache.set(page, {
            expires_at: expiresAt,
            payload,
          });
          return {};
        }
        if (sql.includes("INSERT INTO pixabay_video_cache")) {
          const [key, expiresAt, payload] = this.values;
          database.pixabayCache.set(key, {
            expires_at: expiresAt,
            payload,
          });
          return {};
        }
        throw new Error(`Unexpected run() query: ${sql}`);
      },
    };
  }
}

function makeEnv(options = {}) {
  const database = new MemoryDatabase(options);
  return {
    database,
    env: {
      DB: database,
      YOUTUBE_API_KEY: options.apiKey ?? "test-key",
      KINOCHECK_API_KEY: options.kinocheckApiKey,
      PIXABAY_API_KEY: options.pixabayApiKey,
      YOUTUBE_SEARCH_RATE_LIMITER: {
        async limit() {
          return { success: !options.rateLimited };
        },
      },
      KINOCHECK_RATE_LIMITER: {
        async limit() {
          return { success: !options.kinocheckRateLimited };
        },
      },
      PIXABAY_RATE_LIMITER: {
        async limit() {
          return { success: !options.pixabayRateLimited };
        },
      },
    },
  };
}

function makeRequest(
  path = "/youtube/search?q=sample&limit=5",
  headers = { "CF-Connecting-IP": "192.0.2.1" },
) {
  return new Request(`https://test.workers.dev${path}`, {
    headers,
  });
}

function makeKinoCheckRequest(
  path = "/kinocheck/trailers/trending?page=1",
  headers = { "CF-Connecting-IP": "192.0.2.1" },
) {
  return new Request(`https://test.workers.dev${path}`, {
    headers,
  });
}

function makePixabayRequest(
  path = "/pixabay/videos/search?q=nature",
  headers = { "CF-Connecting-IP": "192.0.2.1" },
) {
  return new Request(`https://test.workers.dev${path}`, {
    headers,
  });
}

test("proxies Pixabay video searches without exposing the API key", async (t) => {
  const { env, database } = makeEnv({
    pixabayApiKey: "pixabay-test-secret",
  });
  let upstreamUrl;
  t.mock.method(globalThis, "fetch", async (url) => {
    upstreamUrl = new URL(url);
    return Response.json({
      total: 1,
      hits: [{ id: 42, tags: "nature" }],
    });
  });

  const response = await worker.fetch(makePixabayRequest(), env);
  const payload = await response.json();

  assert.equal(response.status, 200);
  assert.equal(upstreamUrl.hostname, "pixabay.com");
  assert.equal(upstreamUrl.pathname, "/api/videos/");
  assert.equal(upstreamUrl.searchParams.get("key"), "pixabay-test-secret");
  assert.equal(upstreamUrl.searchParams.get("q"), "nature");
  assert.equal(upstreamUrl.searchParams.get("per_page"), "4");
  assert.equal(upstreamUrl.searchParams.get("page"), "1");
  assert.equal(upstreamUrl.searchParams.get("safesearch"), "true");
  assert.equal(upstreamUrl.searchParams.get("order"), "popular");
  assert.equal(JSON.stringify(payload).includes("pixabay-test-secret"), false);
  assert.equal(database.pixabayCache.size, 1);
});

test("requests and caches distinct Pixabay result pages", async (t) => {
  const { env, database } = makeEnv({
    pixabayApiKey: "pixabay-test-secret",
  });
  let upstreamUrl;
  t.mock.method(globalThis, "fetch", async (url) => {
    upstreamUrl = new URL(url);
    return Response.json({ total: 8, totalHits: 8, hits: [] });
  });

  const response = await worker.fetch(
    makePixabayRequest("/pixabay/videos/search?q=nature&page=2"),
    env,
  );

  assert.equal(response.status, 200);
  assert.equal(upstreamUrl.searchParams.get("page"), "2");
  assert.equal(database.pixabayCache.size, 1);
  assert.ok(database.pixabayCache.has("videos:nature:2"));
});

test("caches normalized Pixabay searches for 24 hours", async (t) => {
  const { env, database } = makeEnv({ pixabayApiKey: "pixabay-test-secret" });
  let fetchCount = 0;
  t.mock.method(globalThis, "fetch", async () => {
    fetchCount += 1;
    return Response.json({ total: 0, hits: [] });
  });

  const firstResponse = await worker.fetch(makePixabayRequest(), env);
  const secondResponse = await worker.fetch(
    makePixabayRequest("/pixabay/videos/search?q=%20NATURE%20"),
    env,
  );

  assert.equal(fetchCount, 1);
  assert.equal(database.pixabayCache.size, 1);
  assert.match(secondResponse.headers.get("Cache-Control"), /max-age=/);
  assert.deepEqual(await secondResponse.json(), await firstResponse.json());
});

test("requires a Worker secret before calling the Pixabay API", async (t) => {
  const { env } = makeEnv();
  t.mock.method(globalThis, "fetch", async () => {
    throw new Error("Pixabay should not be called without a key.");
  });

  const response = await worker.fetch(makePixabayRequest(), env);

  assert.equal(response.status, 503);
  assert.deepEqual(await response.json(), {
    error: "search_temporarily_unavailable",
  });
});

test("validates Pixabay query length before calling upstream", async (t) => {
  const { env } = makeEnv({ pixabayApiKey: "pixabay-test-secret" });
  t.mock.method(globalThis, "fetch", async () => {
    throw new Error("Pixabay should not be called for invalid queries.");
  });

  const response = await worker.fetch(
    makePixabayRequest("/pixabay/videos/search?q=x"),
    env,
  );

  assert.equal(response.status, 400);
  assert.deepEqual(await response.json(), {
    error: "query_must_be_between_2_and_100_characters",
  });
});

test("rate-limits Pixabay proxy requests by client IP", async (t) => {
  const { env } = makeEnv({
    pixabayApiKey: "pixabay-test-secret",
    pixabayRateLimited: true,
  });
  t.mock.method(globalThis, "fetch", async () => {
    throw new Error("Pixabay should not be called after rate limiting.");
  });

  const response = await worker.fetch(makePixabayRequest(), env);

  assert.equal(response.status, 429);
  assert.deepEqual(await response.json(), { error: "rate_limit_exceeded" });
});

test("proxies KinoCheck trending requests without exposing the API key", async (t) => {
  const { env, database } = makeEnv({
    kinocheckApiKey: "kino-test-secret",
  });
  let upstreamUrl;
  let upstreamHeaders;
  t.mock.method(globalThis, "fetch", async (url, options) => {
    const requestedUrl = new URL(url);
    if (requestedUrl.pathname.endsWith("/videos")) {
      return Response.json({
        items: [{
          id: "abcdefghijk",
          contentDetails: { duration: "PT1M37S" },
        }],
      });
    }
    upstreamUrl = requestedUrl;
    upstreamHeaders = options.headers;
    return Response.json({
      trailer1: { youtube_video_id: "abcdefghijk", title: "Trailer" },
      _metadata: { total_pages: 2 },
    });
  });

  const response = await worker.fetch(
    makeKinoCheckRequest("/kinocheck/trailers/trending?page=2"),
    env,
  );
  const payload = await response.json();

  assert.equal(response.status, 200);
  assert.equal(upstreamUrl.pathname, "/trailers/trending");
  assert.equal(upstreamUrl.searchParams.get("page"), "2");
  assert.equal(upstreamUrl.searchParams.get("limit"), "4");
  assert.equal(upstreamUrl.searchParams.get("language"), "en");
  assert.equal(upstreamHeaders["X-Api-Key"], "kino-test-secret");
  assert.equal(upstreamHeaders["X-Api-Host"], "api.kinocheck.com");
  assert.equal(payload.trailer1.duration_seconds, 97);
  assert.equal(JSON.stringify(payload).includes("kino-test-secret"), false);
  assert.equal(database.kinoCache.size, 1);
});

test("serves KinoCheck pages from its 24-hour shared cache", async (t) => {
  const { env, database } = makeEnv();
  let fetchCount = 0;
  t.mock.method(globalThis, "fetch", async (url) => {
    fetchCount += 1;
    if (new URL(url).pathname.endsWith("/videos")) {
      return Response.json({
        items: [{
          id: "abcdefghijk",
          contentDetails: { duration: "PT2M5S" },
        }],
      });
    }
    return Response.json({
      trailer1: { youtube_video_id: "abcdefghijk", title: "Trailer" },
      _metadata: { total_pages: 1 },
    });
  });

  const firstResponse = await worker.fetch(makeKinoCheckRequest(), env);
  const secondResponse = await worker.fetch(makeKinoCheckRequest(), env);
  const firstPayload = await firstResponse.json();
  const secondPayload = await secondResponse.json();

  assert.equal(fetchCount, 2);
  assert.equal(database.kinoCache.size, 1);
  assert.match(secondResponse.headers.get("Cache-Control"), /max-age=/);
  assert.deepEqual(secondPayload, firstPayload);
  assert.equal(secondPayload.trailer1.duration_seconds, 125);
  assert.equal(fetchCount, 2);
});

test("keeps KinoCheck trailers available when duration lookup fails", async (t) => {
  const { env } = makeEnv();
  t.mock.method(globalThis, "fetch", async (url) => {
    if (new URL(url).pathname.endsWith("/videos")) {
      return new Response(null, { status: 403 });
    }
    return Response.json({
      trailer1: { youtube_video_id: "abcdefghijk", title: "Trailer" },
      _metadata: { total_pages: 1 },
    });
  });

  const response = await worker.fetch(makeKinoCheckRequest(), env);
  const payload = await response.json();

  assert.equal(response.status, 200);
  assert.equal(payload.trailer1.title, "Trailer");
  assert.equal(payload.trailer1.duration_seconds, null);
});

test("enriches cached KinoCheck pages that predate duration data", async (t) => {
  const { env, database } = makeEnv();
  database.kinoCache.set(1, {
    expires_at: Math.floor(Date.now() / 1000) + 3600,
    payload: JSON.stringify({
      trailer1: { youtube_video_id: "abcdefghijk", title: "Trailer" },
      _metadata: { total_pages: 1 },
    }),
  });
  let fetchCount = 0;
  t.mock.method(globalThis, "fetch", async (url) => {
    fetchCount += 1;
    assert.equal(new URL(url).pathname.endsWith("/videos"), true);
    return Response.json({
      items: [{
        id: "abcdefghijk",
        contentDetails: { duration: "PT3M" },
      }],
    });
  });

  const response = await worker.fetch(makeKinoCheckRequest(), env);
  const payload = await response.json();

  assert.equal(response.status, 200);
  assert.equal(payload.trailer1.duration_seconds, 180);
  assert.equal(fetchCount, 1);
  assert.equal(
    JSON.parse(database.kinoCache.get(1).payload)
      .trailer1.duration_seconds,
    180,
  );
});

test("does not send an API-key header when KinoCheck key is unset", async (t) => {
  const { env } = makeEnv();
  let upstreamHeaders;
  t.mock.method(globalThis, "fetch", async (_url, options) => {
    upstreamHeaders = options.headers;
    return Response.json([]);
  });

  const response = await worker.fetch(makeKinoCheckRequest(), env);

  assert.equal(response.status, 200);
  assert.equal(upstreamHeaders["X-Api-Key"], undefined);
  assert.equal(upstreamHeaders["X-Api-Host"], undefined);
});

test("validates KinoCheck pagination before calling upstream", async (t) => {
  const { env } = makeEnv();
  t.mock.method(globalThis, "fetch", async () => {
    throw new Error("KinoCheck should not be called for invalid pages.");
  });

  const response = await worker.fetch(
    makeKinoCheckRequest("/kinocheck/trailers/trending?page=21"),
    env,
  );

  assert.equal(response.status, 400);
  assert.deepEqual(await response.json(), {
    error: "page_must_be_between_1_and_20",
  });
});

test("rate-limits KinoCheck proxy requests by client IP", async (t) => {
  const { env } = makeEnv({ kinocheckRateLimited: true });
  t.mock.method(globalThis, "fetch", async () => {
    throw new Error("KinoCheck should not be called after rate limiting.");
  });

  const response = await worker.fetch(makeKinoCheckRequest(), env);

  assert.equal(response.status, 429);
  assert.deepEqual(await response.json(), { error: "rate_limit_exceeded" });
});

test("searches YouTube and returns only mapped video results", async (t) => {
  const { env, database } = makeEnv();
  const requestedUrls = [];
  t.mock.method(globalThis, "fetch", async (url) => {
    const requestedUrl = new URL(url);
    requestedUrls.push(requestedUrl);
    if (requestedUrl.pathname.endsWith("/videos")) {
      return Response.json({
        items: [{
          id: "abcdefghijk",
          contentDetails: { duration: "PT1H2M3S" },
        }],
      });
    }
    return Response.json({ items: [{
      id: { videoId: "abcdefghijk" },
      snippet: {
        title: "Test video",
        channelTitle: "Test channel",
        thumbnails: { high: { url: "https://example.test/thumb.jpg" } },
      },
    }] });
  });

  const response = await worker.fetch(makeRequest(), env);
  const payload = await response.json();

  assert.equal(response.status, 200);
  assert.equal(payload.items[0].source_id, "abcdefghijk");
  assert.equal(payload.items[0].duration_seconds, 3723);
  assert.equal(payload.items[0].download_allowed, false);
  assert.equal(requestedUrls[0].searchParams.get("key"), "test-key");
  assert.equal(requestedUrls[1].searchParams.get("part"), "contentDetails");
  assert.equal(requestedUrls[1].searchParams.get("id"), "abcdefghijk");
  assert.equal(JSON.stringify(payload).includes("test-key"), false);
  assert.equal(database.searches, 1);
});

test("passes YouTube page tokens through and returns the next token", async (t) => {
  const { env } = makeEnv();
  let searchUrl;
  t.mock.method(globalThis, "fetch", async (url) => {
    const requestedUrl = new URL(url);
    if (requestedUrl.pathname.endsWith("/videos")) {
      return Response.json({ items: [] });
    }
    searchUrl = requestedUrl;
    return Response.json({
      nextPageToken: "following-cursor",
      items: [{
        id: { videoId: "abcdefghijk" },
        snippet: { title: "Test video" },
      }],
    });
  });

  const response = await worker.fetch(
    makeRequest("/youtube/search?q=sample&limit=5&pageToken=current-cursor"),
    env,
  );
  const payload = await response.json();

  assert.equal(response.status, 200);
  assert.equal(searchUrl.searchParams.get("pageToken"), "current-cursor");
  assert.equal(payload.nextPageToken, "following-cursor");
  assert.equal(payload.items[0].source_id, "abcdefghijk");
});

test("serves a cached query without spending another YouTube search", async (t) => {
  const { env, database } = makeEnv();
  let fetchCount = 0;
  t.mock.method(globalThis, "fetch", async (url) => {
    fetchCount += 1;
    const requestedUrl = new URL(url);
    if (requestedUrl.pathname.endsWith("/videos")) {
      return Response.json({
        items: [{
          id: "abcdefghijk",
          contentDetails: { duration: "PT2M5S" },
        }],
      });
    }
    return Response.json({ items: [{
      id: { videoId: "abcdefghijk" },
      snippet: { title: "Test video" },
    }] });
  });

  const firstResponse = await worker.fetch(makeRequest(), env);
  const secondResponse = await worker.fetch(makeRequest(), env);

  assert.equal(fetchCount, 2);
  assert.equal(database.searches, 1);
  assert.equal(
    (await firstResponse.json()).items[0].duration_seconds,
    125,
  );
  assert.equal(
    (await secondResponse.json()).items[0].duration_seconds,
    125,
  );
});

test("keeps search results available when duration lookup fails", async (t) => {
  const { env } = makeEnv();
  t.mock.method(globalThis, "fetch", async (url) => {
    const requestedUrl = new URL(url);
    if (requestedUrl.pathname.endsWith("/videos")) {
      return new Response(null, { status: 403 });
    }
    return Response.json({ items: [{
      id: { videoId: "abcdefghijk" },
      snippet: { title: "Test video" },
    }] });
  });

  const response = await worker.fetch(makeRequest(), env);
  const payload = await response.json();

  assert.equal(response.status, 200);
  assert.equal(payload.items[0].source_id, "abcdefghijk");
  assert.equal(payload.items[0].duration_seconds, null);
});

test("rejects searches after the shared daily cap", async (t) => {
  const { env } = makeEnv({ searches: 80 });
  t.mock.method(globalThis, "fetch", async () => {
    throw new Error("The YouTube API should not be called.");
  });

  const response = await worker.fetch(makeRequest(), env);

  assert.equal(response.status, 429);
  assert.deepEqual(await response.json(), {
    error: "daily_search_limit_reached",
  });
});

test("rejects excessive requests from one IP", async (t) => {
  const { env, database } = makeEnv({ rateLimited: true });
  t.mock.method(globalThis, "fetch", async () => {
    throw new Error("The YouTube API should not be called.");
  });

  const response = await worker.fetch(makeRequest(), env);

  assert.equal(response.status, 429);
  assert.equal(database.searches, 0);
});

test("validates the query before accessing YouTube", async (t) => {
  const { env, database } = makeEnv();
  t.mock.method(globalThis, "fetch", async () => {
    throw new Error("The YouTube API should not be called.");
  });

  const response = await worker.fetch(
    makeRequest("/youtube/search?q=x"),
    env,
  );

  assert.equal(response.status, 400);
  assert.equal(database.searches, 0);
});

test("releases a quota reservation after an upstream failure", async (t) => {
  const { env, database } = makeEnv();
  t.mock.method(globalThis, "fetch", async () => new Response(null, {
    status: 403,
  }));

  const response = await worker.fetch(makeRequest(), env);

  assert.equal(response.status, 503);
  assert.equal(database.searches, 0);
});
