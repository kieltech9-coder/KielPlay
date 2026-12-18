CREATE TABLE IF NOT EXISTS kinocheck_trending_cache (
    page INTEGER PRIMARY KEY,
    expires_at INTEGER NOT NULL,
    payload TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_kinocheck_trending_cache_expiry
    ON kinocheck_trending_cache (expires_at);
