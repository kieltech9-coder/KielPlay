CREATE TABLE IF NOT EXISTS daily_search_quota (
    quota_key TEXT PRIMARY KEY,
    day TEXT NOT NULL,
    searches INTEGER NOT NULL CHECK (searches >= 0)
);

CREATE TABLE IF NOT EXISTS youtube_search_cache (
    cache_key TEXT PRIMARY KEY,
    expires_at INTEGER NOT NULL,
    payload TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_youtube_search_cache_expiry
    ON youtube_search_cache (expires_at);
