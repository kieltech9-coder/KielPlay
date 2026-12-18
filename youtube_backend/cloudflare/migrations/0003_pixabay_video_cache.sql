CREATE TABLE IF NOT EXISTS pixabay_video_cache (
    cache_key TEXT PRIMARY KEY,
    expires_at INTEGER NOT NULL,
    payload TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_pixabay_video_cache_expiry
    ON pixabay_video_cache (expires_at);
