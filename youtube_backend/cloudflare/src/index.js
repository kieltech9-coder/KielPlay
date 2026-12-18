const YOUTUBE_SEARCH_URL = "https://www.googleapis.com/youtube/v3/search";
const YOUTUBE_VIDEOS_URL = "https://www.googleapis.com/youtube/v3/videos";
const KINOCHECK_TRENDING_URL =
  "https://api.kinocheck.com/trailers/trending";
const PIXABAY_VIDEOS_URL = "https://pixabay.com/api/videos/";
const YOUTUBE_DAILY_SEARCH_LIMIT = 80;
const SEARCH_CACHE_TTL_SECONDS = 300;
const KINOCHECK_CACHE_TTL_SECONDS = 86400;
const KINOCHECK_PAGE_SIZE = 4;
const KINOCHECK_MAX_PAGES = 20;
const PIXABAY_CACHE_TTL_SECONDS = 86400;
const PIXABAY_PAGE_SIZE = 4;
const VIDEO_ID_PATTERN = /^[A-Za-z0-9_-]{11}$/;

function jsonResponse(body, status = 200, cacheControl = "no-store") {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      "Cache-Control": cacheControl,
      "Content-Type": "application/json; charset=utf-8",
    },
  });
}

function utcDay(timestamp) {
  return new Date(timestamp * 1000).toISOString().slice(0, 10);
}

function normalizeQuery(value) {
  return typeof value === "string" ? value.trim().replace(/\s+/g, " ") : "";
}

function toVideoItems(payload) {
  if (!payload || !Array.isArray(payload.items)) {
    throw new Error("YouTube returned an unexpected response.");
  }

  return payload.items.flatMap((result) => {
    const videoId = result?.id?.videoId;
    if (typeof videoId !== "string" || !VIDEO_ID_PATTERN.test(videoId)) {
      return [];
    }

    const snippet = result.snippet || {};
    const thumbnails = snippet.thumbnails || {};
    const thumbnail = ["maxres", "high", "medium", "default"]
      .map((size) => thumbnails[size]?.url)
      .find((url) => typeof url === "string") || null;

    return [{
      id: videoId,
      source_id: videoId,
      source: "YouTube",
      title: typeof snippet.title === "string" ? snippet.title : "YouTube video",
      creator: typeof snippet.channelTitle === "string"
        ? snippet.channelTitle
        : "YouTube",
      thumbnail,
      published_at: snippet.publishedAt || null,
      duration_seconds: null,
      online: true,
      download_allowed: false,
    }];
  });
}

function parseYouTubeDuration(value) {
  const match = /^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$/.exec(value || "");
  if (!match || !match.slice(1).some(Boolean)) {
    return null;
  }
  return Number(match[1] || 0) * 3600
    + Number(match[2] || 0) * 60
    + Number(match[3] || 0);
}

async function fetchYouTubeDurations(videoIds, apiKey) {
  const durations = new Map();
  const ids = [...new Set(videoIds)]
    .filter((id) => typeof id === "string" && VIDEO_ID_PATTERN.test(id));
  if (!apiKey || ids.length === 0) {
    return durations;
  }

  const detailsUrl = new URL(YOUTUBE_VIDEOS_URL);
  detailsUrl.search = new URLSearchParams({
    part: "contentDetails",
    id: ids.join(","),
    key: apiKey,
  });
  try {
    const response = await fetch(detailsUrl, {
      headers: { "User-Agent": "KielPlay/1.0" },
      signal: AbortSignal.timeout(12000),
    });
    if (!response.ok) {
      console.warn(
        `YouTube duration lookup returned HTTP ${response.status}.`,
      );
      return durations;
    }

    const payload = await response.json();
    return new Map(
      (Array.isArray(payload.items) ? payload.items : [])
        .map((video) => [
          video?.id,
          parseYouTubeDuration(video?.contentDetails?.duration),
        ]),
    );
  } catch (error) {
    console.warn(
      `YouTube duration lookup failed (${error?.name || "Error"}).`,
    );
    return durations;
  }
}

function getKinoCheckVideoRecords(payload) {
  const records = Array.isArray(payload)
    ? payload
    : payload && typeof payload === "object"
      ? Object.values(payload)
      : [];
  return records.filter(
    (value) => value && typeof value === "object"
      && typeof value.youtube_video_id === "string",
  );
}

async function addKinoCheckDurations(payload, youtubeApiKey) {
  const videos = getKinoCheckVideoRecords(payload);
  const durations = await fetchYouTubeDurations(
    videos.map((video) => video.youtube_video_id),
    youtubeApiKey,
  );
  for (const video of videos) {
    video.duration_seconds = durations.get(video.youtube_video_id) ?? null;
  }
  return payload;
}

async function reserveDailySearch(db, day) {
  return db.prepare(`
    INSERT INTO daily_search_quota (quota_key, day, searches)
    VALUES ('global', ?, 1)
    ON CONFLICT (quota_key) DO UPDATE SET
      day = excluded.day,
      searches = CASE
        WHEN daily_search_quota.day = excluded.day
        THEN daily_search_quota.searches + 1
        ELSE 1
      END
    WHERE daily_search_quota.day <> excluded.day
       OR daily_search_quota.searches < ?
    RETURNING searches
  `).bind(day, YOUTUBE_DAILY_SEARCH_LIMIT).first();
}

async function releaseDailySearch(db, day) {
  await db.prepare(`
    UPDATE daily_search_quota
    SET searches = CASE WHEN searches > 0 THEN searches - 1 ELSE 0 END
    WHERE quota_key = 'global' AND day = ?
  `).bind(day).run();
}

async function readCachedSearch(db, cacheKey, now) {
  const cached = await db.prepare(`
    SELECT expires_at, payload
    FROM youtube_search_cache
    WHERE cache_key = ? AND expires_at > ?
  `).bind(cacheKey, now).first();
  if (!cached) {
    return null;
  }

  try {
    const payload = JSON.parse(cached.payload);
    return {
      items: Array.isArray(payload) ? payload : payload.items,
      nextPageToken: Array.isArray(payload)
        ? null
        : payload.nextPageToken || null,
      expiresAt: cached.expires_at,
    };
  } catch {
    console.error("Discarding invalid cached YouTube search data.");
    await db.prepare(`
      DELETE FROM youtube_search_cache WHERE cache_key = ?
    `).bind(cacheKey).run();
    return null;
  }
}

async function readCachedKinoCheckPage(db, page, now) {
  const cached = await db.prepare(`
    SELECT expires_at, payload
    FROM kinocheck_trending_cache
    WHERE page = ? AND expires_at > ?
  `).bind(page, now).first();
  if (!cached) {
    return null;
  }

  try {
    return {
      payload: JSON.parse(cached.payload),
      expiresAt: cached.expires_at,
    };
  } catch {
    console.error("Discarding invalid cached KinoCheck data.");
    await db.prepare(`
      DELETE FROM kinocheck_trending_cache WHERE page = ?
    `).bind(page).run();
    return null;
  }
}

async function writeCachedKinoCheckPage(db, page, payload, now) {
  await db.prepare(`
    DELETE FROM kinocheck_trending_cache WHERE expires_at <= ?
  `).bind(now).run();
  await db.prepare(`
    INSERT INTO kinocheck_trending_cache (page, expires_at, payload)
    VALUES (?, ?, ?)
    ON CONFLICT (page) DO UPDATE SET
      expires_at = excluded.expires_at,
      payload = excluded.payload
  `).bind(
    page,
    now + KINOCHECK_CACHE_TTL_SECONDS,
    JSON.stringify(payload),
  ).run();
}

async function readCachedPixabaySearch(db, cacheKey, now) {
  const cached = await db.prepare(`
    SELECT expires_at, payload
    FROM pixabay_video_cache
    WHERE cache_key = ? AND expires_at > ?
  `).bind(cacheKey, now).first();
  if (!cached) {
    return null;
  }

  try {
    return {
      payload: JSON.parse(cached.payload),
      expiresAt: cached.expires_at,
    };
  } catch {
    console.error("Discarding invalid cached Pixabay data.");
    await db.prepare(`
      DELETE FROM pixabay_video_cache WHERE cache_key = ?
    `).bind(cacheKey).run();
    return null;
  }
}

async function writeCachedPixabaySearch(db, cacheKey, payload, now) {
  await db.prepare(`
    DELETE FROM pixabay_video_cache WHERE expires_at <= ?
  `).bind(now).run();
  await db.prepare(`
    INSERT INTO pixabay_video_cache (cache_key, expires_at, payload)
    VALUES (?, ?, ?)
    ON CONFLICT (cache_key) DO UPDATE SET
      expires_at = excluded.expires_at,
      payload = excluded.payload
  `).bind(
    cacheKey,
    now + PIXABAY_CACHE_TTL_SECONDS,
    JSON.stringify(payload),
  ).run();
}

async function fetchPixabayVideos(query, page, apiKey) {
  const url = new URL(PIXABAY_VIDEOS_URL);
  url.search = new URLSearchParams({
    key: apiKey,
    q: query,
    page: String(page),
    per_page: String(PIXABAY_PAGE_SIZE),
    safesearch: "true",
    order: "popular",
  });

  let response;
  try {
    response = await fetch(url, {
      headers: { "User-Agent": "KielPlay/1.0" },
      signal: AbortSignal.timeout(12000),
    });
  } catch (error) {
    console.warn(
      `Pixabay request failed (${error?.name || "Error"}).`,
    );
    throw new Error("Pixabay videos are temporarily unavailable.");
  }

  if (!response.ok) {
    console.warn(`Pixabay returned HTTP ${response.status}.`);
    throw new Error("Pixabay videos are temporarily unavailable.");
  }

  let payload;
  try {
    payload = await response.json();
  } catch {
    throw new Error("Pixabay returned an invalid response.");
  }
  if (!payload || typeof payload !== "object" || !Array.isArray(payload.hits)) {
    throw new Error("Pixabay returned an invalid response.");
  }
  return payload;
}

async function fetchKinoCheckTrending(page, apiKey, youtubeApiKey) {
  const url = new URL(KINOCHECK_TRENDING_URL);
  url.search = new URLSearchParams({
    language: "en",
    limit: String(KINOCHECK_PAGE_SIZE),
    page: String(page),
  });

  const headers = {
    Accept: "application/json",
    "User-Agent": "KielPlay/1.0",
  };
  if (apiKey) {
    headers["X-Api-Key"] = apiKey;
    headers["X-Api-Host"] = "api.kinocheck.com";
  }

  let response;
  try {
    response = await fetch(url, {
      headers,
      signal: AbortSignal.timeout(12000),
    });
  } catch (error) {
    console.warn(
      `KinoCheck request failed (${error?.name || "Error"}).`,
    );
    throw new Error("KinoCheck trailers are temporarily unavailable.");
  }

  if (!response.ok) {
    console.warn(`KinoCheck returned HTTP ${response.status}.`);
    throw new Error("KinoCheck trailers are temporarily unavailable.");
  }

  let payload;
  try {
    payload = await response.json();
  } catch {
    throw new Error("KinoCheck returned an invalid response.");
  }
  const hasVideoRecord = payload
    && typeof payload === "object"
    && !Array.isArray(payload)
    && Object.values(payload).some(
      (value) => value && typeof value === "object"
        && typeof value.youtube_video_id === "string",
    );
  if (
    !Array.isArray(payload)
    && (!payload || typeof payload !== "object"
      || (!hasVideoRecord && !("_metadata" in payload)))
  ) {
    throw new Error("KinoCheck returned an invalid response.");
  }
  return addKinoCheckDurations(payload, youtubeApiKey);
}

async function handleKinoCheckTrending(request, env) {
  const url = new URL(request.url);
  if (url.pathname !== "/kinocheck/trailers/trending") {
    return jsonResponse({ error: "not_found" }, 404);
  }
  if (request.method !== "GET") {
    return jsonResponse({ error: "method_not_allowed" }, 405);
  }

  const pageValue = url.searchParams.get("page") || "1";
  if (!/^[1-9]\d*$/.test(pageValue)) {
    return jsonResponse({ error: "page_must_be_between_1_and_20" }, 400);
  }
  const page = Number(pageValue);
  if (page > KINOCHECK_MAX_PAGES) {
    return jsonResponse({ error: "page_must_be_between_1_and_20" }, 400);
  }

  const clientIp = request.headers.get("CF-Connecting-IP") || "unknown";
  const rateLimit = await env.KINOCHECK_RATE_LIMITER.limit({
    key: clientIp,
  });
  if (!rateLimit.success) {
    return jsonResponse({ error: "rate_limit_exceeded" }, 429);
  }

  const now = Math.floor(Date.now() / 1000);
  try {
    const cached = await readCachedKinoCheckPage(env.DB, page, now);
    if (cached) {
      const needsDurationEnrichment = (
        getKinoCheckVideoRecords(cached.payload)
      ).some(
        (video) => !Object.prototype.hasOwnProperty.call(
          video,
          "duration_seconds",
        ),
      );
      if (needsDurationEnrichment) {
        cached.payload = await addKinoCheckDurations(
          cached.payload,
          env.YOUTUBE_API_KEY,
        );
        await writeCachedKinoCheckPage(env.DB, page, cached.payload, now);
      }
      return jsonResponse(
        cached.payload,
        200,
        `public, max-age=${Math.max(0, cached.expiresAt - now)}`,
      );
    }

    const payload = await fetchKinoCheckTrending(
      page,
      env.KINOCHECK_API_KEY,
      env.YOUTUBE_API_KEY,
    );
    await writeCachedKinoCheckPage(env.DB, page, payload, now);
    return jsonResponse(
      payload,
      200,
      `public, max-age=${KINOCHECK_CACHE_TTL_SECONDS}`,
    );
  } catch (error) {
    console.error(
      `KinoCheck proxy failed (${error?.name || "Error"}).`,
    );
    return jsonResponse(
      { error: "trailers_temporarily_unavailable" },
      503,
    );
  }
}

async function handlePixabaySearch(request, env) {
  const url = new URL(request.url);
  if (url.pathname !== "/pixabay/videos/search") {
    return jsonResponse({ error: "not_found" }, 404);
  }
  if (request.method !== "GET") {
    return jsonResponse({ error: "method_not_allowed" }, 405);
  }

  const query = normalizeQuery(url.searchParams.get("q"));
  if (query.length < 2 || query.length > 100) {
    return jsonResponse({
      error: "query_must_be_between_2_and_100_characters",
    }, 400);
  }
  const pageValue = url.searchParams.get("page") || "1";
  if (!/^\d{1,3}$/.test(pageValue) || Number(pageValue) < 1 || Number(pageValue) > 100) {
    return jsonResponse({ error: "page_must_be_between_1_and_100" }, 400);
  }
  const page = Number(pageValue);

  const apiKey = env.PIXABAY_API_KEY;
  if (!apiKey) {
    console.error("The PIXABAY_API_KEY Worker secret is not configured.");
    return jsonResponse({ error: "search_temporarily_unavailable" }, 503);
  }

  const clientIp = request.headers.get("CF-Connecting-IP") || "unknown";
  const rateLimit = await env.PIXABAY_RATE_LIMITER.limit({
    key: clientIp,
  });
  if (!rateLimit.success) {
    return jsonResponse({ error: "rate_limit_exceeded" }, 429);
  }

  const normalizedQuery = query.toLocaleLowerCase("en-US");
  const cacheKey = `videos:${normalizedQuery}:${page}`;
  const now = Math.floor(Date.now() / 1000);
  try {
    const cached = await readCachedPixabaySearch(env.DB, cacheKey, now);
    if (cached) {
      return jsonResponse(
        cached.payload,
        200,
        `public, max-age=${Math.max(0, cached.expiresAt - now)}`,
      );
    }

    const payload = await fetchPixabayVideos(query, page, apiKey);
    await writeCachedPixabaySearch(env.DB, cacheKey, payload, now);
    return jsonResponse(
      payload,
      200,
      `public, max-age=${PIXABAY_CACHE_TTL_SECONDS}`,
    );
  } catch (error) {
    console.error(
      `Pixabay proxy failed (${error?.name || "Error"}).`,
    );
    return jsonResponse(
      { error: "search_temporarily_unavailable" },
      503,
    );
  }
}

async function fetchYouTubeResults(query, limit, apiKey, pageToken) {
  const url = new URL(YOUTUBE_SEARCH_URL);
  const params = {
    part: "snippet",
    q: query,
    type: "video",
    maxResults: String(limit),
    safeSearch: "moderate",
    key: apiKey,
  };
  if (pageToken) {
    params.pageToken = pageToken;
  }
  url.search = new URLSearchParams(params);

  let response;
  try {
    response = await fetch(url, {
      headers: { "User-Agent": "KielPlay/1.0" },
      signal: AbortSignal.timeout(12000),
    });
  } catch (error) {
    console.warn(
      `YouTube search request failed (${error?.name || "Error"}).`,
    );
    throw new Error("YouTube search is temporarily unavailable.");
  }

  if (!response.ok) {
    console.warn(`YouTube search returned HTTP ${response.status}.`);
    throw new Error("YouTube search is temporarily unavailable.");
  }

  let payload;
  try {
    payload = await response.json();
    const items = toVideoItems(payload);
    if (items.length === 0) {
      return {
        items,
        nextPageToken: payload.nextPageToken || null,
      };
    }
    const durations = await fetchYouTubeDurations(
      items.map((item) => item.source_id),
      apiKey,
    );
    return {
      items: items.map((item) => ({
        ...item,
        duration_seconds: durations.get(item.source_id) ?? null,
      })),
      nextPageToken: payload.nextPageToken || null,
    };
  } catch (error) {
    console.warn(
      `YouTube search response could not be processed (${error?.name || "Error"}).`,
    );
    throw new Error("YouTube search is temporarily unavailable.");
  }
}

async function handleSearch(request, env) {
  const url = new URL(request.url);
  if (url.pathname !== "/youtube/search") {
    return jsonResponse({ error: "not_found" }, 404);
  }
  if (request.method !== "GET") {
    return jsonResponse({ error: "method_not_allowed" }, 405);
  }

  const query = normalizeQuery(url.searchParams.get("q"));
  if (query.length < 2 || query.length > 100) {
    return jsonResponse({
      error: "query_must_be_between_2_and_100_characters",
    }, 400);
  }

  const limitValue = url.searchParams.get("limit") || "5";
  if (!/^[1-5]$/.test(limitValue)) {
    return jsonResponse({ error: "limit_must_be_between_1_and_5" }, 400);
  }
  const limit = Number(limitValue);
  const pageToken = url.searchParams.get("pageToken") || "";
  if (pageToken.length > 512 || /[\u0000-\u001f]/.test(pageToken)) {
    return jsonResponse({ error: "invalid_page_token" }, 400);
  }

  const apiKey = env.YOUTUBE_API_KEY;
  if (!apiKey) {
    console.error("The YOUTUBE_API_KEY Worker secret is not configured.");
    return jsonResponse({ error: "search_temporarily_unavailable" }, 503);
  }

  const clientIp = request.headers.get("CF-Connecting-IP") || "unknown";
  const rateLimit = await env.YOUTUBE_SEARCH_RATE_LIMITER.limit({
    key: clientIp,
  });
  if (!rateLimit.success) {
    return jsonResponse(
      { error: "rate_limit_exceeded" },
      429,
      "no-store",
    );
  }

  const now = Math.floor(Date.now() / 1000);
  const cacheKey = `${query.toLocaleLowerCase("en-US")}\n${limit}\n${pageToken}`;

  try {
    const cached = await readCachedSearch(env.DB, cacheKey, now);
    if (cached) {
      return jsonResponse(
        { items: cached.items, nextPageToken: cached.nextPageToken },
        200,
        `public, max-age=${Math.max(0, cached.expiresAt - now)}`,
      );
    }

    const day = utcDay(now);
    const reservation = await reserveDailySearch(env.DB, day);
    if (!reservation) {
      return jsonResponse(
        { error: "daily_search_limit_reached" },
        429,
        "no-store",
      );
    }

    let searchResults;
    try {
      searchResults = await fetchYouTubeResults(
        query,
        limit,
        apiKey,
        pageToken,
      );
    } catch (error) {
      try {
        await releaseDailySearch(env.DB, day);
      } catch {
        console.error("Could not release a failed YouTube search reservation.");
      }
      return jsonResponse(
        { error: error.message },
        503,
        "no-store",
      );
    }

    await env.DB.prepare(`
      DELETE FROM youtube_search_cache WHERE expires_at <= ?
    `).bind(now).run();
    await env.DB.prepare(`
      INSERT INTO youtube_search_cache (cache_key, expires_at, payload)
      VALUES (?, ?, ?)
      ON CONFLICT (cache_key) DO UPDATE SET
        expires_at = excluded.expires_at,
        payload = excluded.payload
    `).bind(
      cacheKey,
      now + SEARCH_CACHE_TTL_SECONDS,
      JSON.stringify(searchResults),
    ).run();

    return jsonResponse(
      searchResults,
      200,
      `public, max-age=${SEARCH_CACHE_TTL_SECONDS}`,
    );
  } catch (error) {
    console.error(
      `The YouTube search database operation failed (${error?.name || "Error"}).`,
    );
    return jsonResponse(
      { error: "search_temporarily_unavailable" },
      503,
      "no-store",
    );
  }
}

export default {
  fetch(request, env) {
    const { pathname } = new URL(request.url);
    if (pathname === "/kinocheck/trailers/trending") {
      return handleKinoCheckTrending(request, env);
    }
    if (pathname === "/pixabay/videos/search") {
      return handlePixabaySearch(request, env);
    }
    return handleSearch(request, env);
  },
};
