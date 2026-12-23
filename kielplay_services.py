# Copyright (c) 2026 Onyekwere Ezekiel
# Proprietary software

import base64
import ctypes
import html
import json
import logging
import math
import os
import re
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote, urljoin, urlparse
from types import SimpleNamespace

from tinytag import TinyTag, TinyTagException
import requests


APP_NAME = "KielPlay"


class TinyTagMetadata:
    def __init__(self, tags):
        self.tags = {
            field: getattr(tags, field)
            for field in ("title", "artist", "album", "genre", "year")
            if getattr(tags, field, None)
        }
        self.info = SimpleNamespace(
            length=tags.duration,
            channels=tags.channels,
        )
        self.pictures = []
        for image_name in (
            "front_cover",
            "back_cover",
            "media",
            "other",
            "any",
        ):
            image = getattr(tags.images, image_name, None)
            if image is not None:
                data = getattr(image, "data", None)
                if data:
                    self.pictures.append(SimpleNamespace(data=data))


def read_media_metadata(path):
    tags = TinyTag.get(path, image=True)
    if not tags:
        return None
    return TinyTagMetadata(tags)


MediaMetadataError = TinyTagException


def application_base_dir():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


BASE_DIR = application_base_dir()
CONFIG_DIR = Path(os.environ.get("APPDATA", Path.home())) / "KielTech Media Hub"
CONFIG_DIR.mkdir(parents=True, exist_ok=True)
THUMBNAIL_CACHE_DIR = CONFIG_DIR / "thumbnails"
THUMBNAIL_CACHE_DIR.mkdir(parents=True, exist_ok=True)
HISTORY_FILE = CONFIG_DIR / "history.json"
PLAYLIST_FILE = CONFIG_DIR / "playlists.json"
HOME_FEED_STATE_FILE = CONFIG_DIR / "home_feed_state.json"
HOME_SOURCE_CACHE_FILE = CONFIG_DIR / "home_source_cache.json"
HOME_CATALOG_CACHE_FILE = CONFIG_DIR / "home_catalog_cache.json"
MEDIA_LIBRARY_CACHE_FILE = CONFIG_DIR / "media_library_cache.json"
SETTINGS_FILE = CONFIG_DIR / "settings.json"
LEGACY_DOWNLOAD_DIR = Path.home() / "Videos" / "KielTech Media Hub"
DOWNLOAD_DIR = Path.home() / "Videos" / "KielPlay"
DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
BRAND_BLUE = "#2B86BE"
BRAND_BLUE_HOVER = "#1F75A8"
BRAND_CYAN = "#62EAF0"
APP_VERSION = "1.0.0"
ACCENT_PALETTES = {
    "KielTech Blue": (BRAND_BLUE, BRAND_BLUE_HOVER, BRAND_CYAN),
    "Zest": ("#f97316", "#ea580c", "#fdba74"),
    "Cobalt": ("#2563eb", "#1d4ed8", "#93c5fd"),
    "Lavender": ("#8b5cf6", "#7c3aed", "#c4b5fd"),
    "Forest": ("#16a34a", "#15803d", "#86efac"),
}
HOME_CATEGORY_QUERIES = {
    "Videos": "trending videos",
    "Cartoons": "full cartoon movies and cartoon episodes",
    "Music": "popular music videos and live performances",
    "Games": "gaming gameplay and walkthroughs",
    "Tech": "technology videos and reviews",
    "Education": "educational videos and documentaries",
    "Nollywood": "Nollywood full movies",
}
HOME_PAGE_SIZE = 16
HOME_SOURCES = ("PeerTube", "Internet Archive", "NASA", "Pixabay")
YOUTUBE_SOURCE = "YouTube"
HOME_YOUTUBE_PAGE_SIZE = 5
KINO_CHECK_SOURCE = "KinoCheck"
HOME_PREFETCH_DELAY_MS = 1800
HOME_SOURCE_PAGE_SIZE = 4
KINO_CHECK_MAX_PAGES = 20
YOUTUBE_SEARCH_ENDPOINT_DEFAULT = (
    "https://kielplay-youtube-search.kieltech75.workers.dev/youtube/search"
)
KINO_CHECK_SEARCH_ENDPOINT_DEFAULT = (
    "https://kielplay-youtube-search.kieltech75.workers.dev/"
    "kinocheck/trailers/trending"
)
PIXABAY_SEARCH_ENDPOINT_DEFAULT = (
    "https://kielplay-youtube-search.kieltech75.workers.dev/"
    "pixabay/videos/search"
)
YOUTUBE_SEARCH_ENDPOINT = os.environ.get(
    "KIELPLAY_YOUTUBE_SEARCH_URL", YOUTUBE_SEARCH_ENDPOINT_DEFAULT
).strip().rstrip("/")
KINO_CHECK_SEARCH_ENDPOINT = os.environ.get(
    "KIELPLAY_KINOCHECK_SEARCH_URL", KINO_CHECK_SEARCH_ENDPOINT_DEFAULT
).strip().rstrip("/")
PIXABAY_SEARCH_ENDPOINT = os.environ.get(
    "KIELPLAY_PIXABAY_SEARCH_URL", PIXABAY_SEARCH_ENDPOINT_DEFAULT
).strip().rstrip("/")
for endpoint_name, endpoint in (
    ("YouTube", YOUTUBE_SEARCH_ENDPOINT),
    ("KinoCheck", KINO_CHECK_SEARCH_ENDPOINT),
    ("Pixabay", PIXABAY_SEARCH_ENDPOINT),
):
    if endpoint:
        parsed_endpoint = urlparse(endpoint)
        if parsed_endpoint.scheme != "https" or not parsed_endpoint.hostname:
            raise ValueError(f"KielPlay's {endpoint_name} search endpoint must use HTTPS.")
PLAYABLE_ONLINE_SOURCES = (*HOME_SOURCES, YOUTUBE_SOURCE)
PEERTUBE_SEARCH_INSTANCE = "https://peertube.tv"
PEERTUBE_OPEN_LICENSES = {
    "attribution": "CC BY",
    "attribution - share alike": "CC BY-SA",
    "public domain": "Public Domain",
    "cc0": "CC0",
}
VIDEO_FILE_EXTENSIONS = {
    ".mp4", ".mkv", ".avi", ".mov", ".webm", ".m4v", ".mpeg", ".mpg",
    ".wmv", ".flv", ".3gp", ".ts", ".ogv",
}
AUDIO_FILE_EXTENSIONS = {
    ".mp3", ".wav", ".m4a", ".flac", ".aac", ".ogg", ".wma", ".opus",
}
SUPPORTED_MEDIA_EXTENSIONS = VIDEO_FILE_EXTENSIONS | AUDIO_FILE_EXTENSIONS

_MEDIA_TOOL_CACHE = {}
_MEDIA_TOOL_CACHE_LOCK = threading.Lock()
_MEDIA_TOOL_LAUNCH_LOCK = threading.Lock()


def _media_tool_environment():
    environment = os.environ.copy()
    path_entries = environment.get("PATH", "").split(os.pathsep)
    environment["PATH"] = os.pathsep.join(
        entry
        for entry in path_entries
        if "ffmpeg" not in os.path.normcase(entry)
    )
    return environment


def run_media_tool(command, timeout, text=True):
    process_options = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": text,
        "env": _media_tool_environment(),
        "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0),
    }
    with _MEDIA_TOOL_LAUNCH_LOCK:
        previous_error_mode = None
        if os.name == "nt":
            error_mode = (
                0x0001  # SEM_FAILCRITICALERRORS
                | 0x0002  # SEM_NOGPFAULTERRORBOX
                | 0x8000  # SEM_NOOPENFILEERRORBOX
            )
            previous_error_mode = ctypes.windll.kernel32.SetErrorMode(
                error_mode
            )
        try:
            process = subprocess.Popen(command, **process_options)
        finally:
            if previous_error_mode is not None:
                ctypes.windll.kernel32.SetErrorMode(previous_error_mode)

    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
        raise
    return subprocess.CompletedProcess(
        command,
        process.returncode,
        stdout,
        stderr,
    )


def media_tool_available(tool_name):
    tool_path = Path(tool_name)
    if not tool_path.is_absolute():
        tool_path = BASE_DIR / tool_path
    if not tool_path.is_file():
        return False
    cache_key = str(tool_path.resolve())
    with _MEDIA_TOOL_CACHE_LOCK:
        if cache_key in _MEDIA_TOOL_CACHE:
            return _MEDIA_TOOL_CACHE[cache_key]
        try:
            result = run_media_tool([str(tool_path), "-version"], timeout=5)
        except (OSError, subprocess.TimeoutExpired) as error:
            logging.warning(
                "Disabling unavailable media tool %s: %s",
                tool_path,
                error,
            )
            _MEDIA_TOOL_CACHE[cache_key] = False
            return False
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "").strip()
            logging.warning(
                "Disabling incompatible media tool %s: %s",
                tool_path,
                detail or f"exited with status {result.returncode}",
            )
            _MEDIA_TOOL_CACHE[cache_key] = False
            return False
        _MEDIA_TOOL_CACHE[cache_key] = True
        return True


def format_size(value):
    if not value:
        return "Unknown size"
    mb = value / (1024 * 1024)
    return f"{mb / 1024:.2f} GB" if mb >= 1024 else f"{mb:.1f} MB"


def load_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def save_json(path, value):
    Path(path).write_text(
        json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8"
    )


class MediaServices:
    @staticmethod
    def peertube_license_label(value):
        value = MediaServices.source_text(value)
        return PEERTUBE_OPEN_LICENSES.get(value.casefold(), value)


    @staticmethod
    def source_text(value, default=""):
        if isinstance(value, (list, tuple)):
            value = next((entry for entry in value if entry), "")
        return value.strip() if isinstance(value, str) else default


    @staticmethod
    def license_label(license_url):
        value = MediaServices.source_text(license_url).casefold()
        if "publicdomain/zero" in value or "creativecommons.org/publicdomain/mark" in value:
            return "Public Domain"
        if "licenses/by-sa/" in value:
            return "CC BY-SA"
        if "licenses/by/" in value:
            return "CC BY"
        return ""


    @staticmethod
    def is_open_download_license(label, license_url=""):
        normalized = re.sub(
            r"[^a-z0-9]+", " ", MediaServices.source_text(label).casefold()
        ).strip()
        url = MediaServices.source_text(license_url).casefold()
        if any(term in normalized for term in ("non commercial", "noncommercial", "no derivatives")):
            return False
        if re.search(r"\b(?:nc|nd)\b", normalized):
            return False
        if "public domain" in normalized or "cc0" in normalized:
            return True
        if "creativecommons.org/publicdomain/" in url:
            return True
        return (
            re.search(r"creativecommons\.org/licenses/by(?:-sa)?/", url) is not None
            or normalized in {"cc by", "cc by sa", "attribution", "attribution share alike"}
            or normalized.startswith("cc by ")
            or normalized.startswith("cc by sa ")
        )


    @staticmethod
    def fetch_source_query_page(
        source, query, offset, page_size, instance_url="", service_endpoint="",
        cursor=None,
    ):
        headers = {"User-Agent": "KielPlay/1.0"}
        if source == YOUTUBE_SOURCE:
            if not service_endpoint:
                raise ValueError("The YouTube search service isn't configured.")
            if offset > 0 and not cursor:
                return [], False, None
            params = {
                "q": query,
                "limit": min(5, max(1, page_size)),
            }
            if cursor:
                params["pageToken"] = cursor
            response = requests.get(
                service_endpoint,
                params=params,
                headers=headers,
                timeout=(4, 12),
            )
            response.raise_for_status()
            payload = response.json()
            items = []
            for result in payload.get("items", []):
                video_id = str(result.get("source_id") or result.get("id") or "")
                if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
                    continue
                items.append({
                    "id": video_id,
                    "source_id": video_id,
                    "source": YOUTUBE_SOURCE,
                    "title": MediaServices.source_text(
                        result.get("title"), "YouTube video"
                    ),
                    "creator": MediaServices.source_text(
                        result.get("creator"), "YouTube"
                    ),
                    "webpage_url": (
                        f"https://www.youtube.com/watch?v={quote(video_id, safe='')}"
                    ),
                    "thumbnail": result.get("thumbnail"),
                    "published_at": result.get("published_at"),
                    "duration": result.get("duration_seconds"),
                    "duration_seconds": result.get("duration_seconds"),
                    "online": True,
                    "download_allowed": False,
                })
            next_cursor = payload.get("nextPageToken")
            return items, bool(next_cursor), next_cursor

        if source == "Pixabay":
            if not PIXABAY_SEARCH_ENDPOINT:
                raise ValueError("The Pixabay search service isn't configured.")
            page_number = offset // max(page_size, 1) + 1
            response = requests.get(
                PIXABAY_SEARCH_ENDPOINT,
                params={"q": query, "page": page_number},
                headers={**headers, "Accept": "application/json"},
                timeout=(4, 12),
            )
            response.raise_for_status()
            payload = response.json()
            items = []
            for result in payload.get("hits", []):
                video_id = result.get("id")
                video_formats = result.get("videos") or {}
                selected = next(
                    (
                        video_formats.get(name)
                        for name in ("large", "medium", "small", "tiny")
                        if (video_formats.get(name) or {}).get("url")
                    ),
                    {},
                )
                stream_url = selected.get("url")
                if not video_id or not stream_url:
                    continue
                items.append({
                    "id": str(video_id),
                    "source_id": str(video_id),
                    "source": source,
                    "title": MediaServices.source_text(result.get("tags"), "Pixabay video"),
                    "creator": f"Pixabay · {MediaServices.source_text(result.get('user'), 'Contributor')}",
                    "webpage_url": result.get("pageURL"),
                    "thumbnail": selected.get("thumbnail"),
                    "stream_url": stream_url,
                    "duration": result.get("duration"),
                    "license": "Pixabay Content License",
                    "license_url": "https://pixabay.com/service/license-summary/",
                    "download_allowed": False,
                    "online": True,
                })
            total_hits = int(payload.get("totalHits", 0) or 0)
            return items, page_number * page_size < total_hits

        if source == "NASA":
            page_number = offset // max(page_size, 1) + 1
            response = requests.get(
                "https://images-api.nasa.gov/search",
                params={
                    "q": query or "NASA space exploration",
                    "media_type": "video",
                    "page": page_number,
                    "page_size": page_size,
                },
                headers=headers,
                timeout=(4, 12),
            )
            response.raise_for_status()
            payload = response.json().get("collection", {})
            nasa_results = payload.get("items", [])

            def fetch_assets(result):
                data = (result.get("data") or [{}])[0]
                nasa_id = data.get("nasa_id")
                collection_url = result.get("href")
                if not nasa_id or not collection_url:
                    return nasa_id, None
                collection_url = collection_url.replace("http://", "https://", 1)
                try:
                    collection_response = requests.get(
                        collection_url,
                        headers=headers,
                        timeout=(4, 12),
                    )
                    collection_response.raise_for_status()
                    assets = collection_response.json()
                except (requests.RequestException, ValueError) as error:
                    logging.warning(
                        "Skipping inaccessible NASA video assets for %s: %s",
                        nasa_id,
                        error,
                    )
                    return nasa_id, None
                return nasa_id, assets

            with ThreadPoolExecutor(
                max_workers=min(4, max(1, len(nasa_results)))
            ) as pool:
                asset_results = list(pool.map(fetch_assets, nasa_results))

            items = []
            for result, (nasa_id, assets) in zip(nasa_results, asset_results):
                data = (result.get("data") or [{}])[0]
                if not nasa_id or not isinstance(assets, list):
                    continue
                video_urls = [
                    asset for asset in assets
                    if isinstance(asset, str) and asset.casefold().endswith(".mp4")
                ]
                stream_url = next(
                    (
                        asset for suffix in ("~medium.mp4", "~large.mp4", "~small.mp4")
                        for asset in video_urls
                        if suffix in asset.casefold()
                    ),
                    video_urls[0] if video_urls else None,
                )
                if not stream_url:
                    continue
                stream_url = stream_url.replace("http://", "https://", 1)
                image_links = [
                    link for link in result.get("links", [])
                    if link.get("render") == "image"
                ]
                thumbnail = next(
                    (
                        link.get("href")
                        for link in image_links
                        if link.get("rel") == "preview"
                    ),
                    image_links[0].get("href") if image_links else None,
                )
                items.append({
                    "id": nasa_id,
                    "source_id": nasa_id,
                    "source": source,
                    "title": MediaServices.source_text(data.get("title"), "NASA video"),
                    "creator": f"NASA · {MediaServices.source_text(data.get('center'), 'Public media')}",
                    "webpage_url": (
                        "https://images.nasa.gov/details/"
                        f"{quote(str(nasa_id), safe='')}.html"
                    ),
                    "thumbnail": requests.utils.requote_uri(thumbnail) if thumbnail else None,
                    "stream_url": requests.utils.requote_uri(stream_url),
                    "published_at": data.get("date_created"),
                    "license": "NASA media; check item rights",
                    "download_allowed": False,
                    "online": True,
                })
            total_hits = int(payload.get("metadata", {}).get("total_hits", 0) or 0)
            return items, page_number * page_size < total_hits

        if source == KINO_CHECK_SOURCE:
            page_number = offset // max(page_size, 1) + 1
            response = requests.get(
                KINO_CHECK_SEARCH_ENDPOINT,
                params={"page": page_number},
                headers={**headers, "Accept": "application/json"},
                timeout=(4, 12),
            )
            response.raise_for_status()
            payload = response.json()
            videos = [
                value for key, value in payload.items()
                if key != "_metadata" and isinstance(value, dict)
            ] if isinstance(payload, dict) else payload
            items = []
            for video in videos:
                video_id = MediaServices.source_text(video.get("youtube_video_id"))
                if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
                    continue
                items.append({
                    "id": video_id,
                    "source_id": video_id,
                    "source": YOUTUBE_SOURCE,
                    "provider": KINO_CHECK_SOURCE,
                    "title": MediaServices.source_text(video.get("title"), "Official trailer"),
                    "duration": video.get("duration_seconds") or video.get("duration"),
                    "duration_seconds": (
                        video.get("duration_seconds") or video.get("duration")
                    ),
                    "webpage_url": f"https://www.youtube.com/watch?v={quote(video_id, safe='')}",
                    "catalog_url": video.get("url"),
                    "thumbnail": video.get("youtube_thumbnail") or video.get("thumbnail"),
                    "published_at": video.get("published"),
                    "online": True,
                    "download_allowed": False,
                })
            metadata = payload.get("_metadata", {}) if isinstance(payload, dict) else {}
            total_pages = int(metadata.get("total_pages", page_number) or page_number)
            has_more = page_number < min(total_pages, KINO_CHECK_MAX_PAGES)
            return items, has_more

        if source == "Internet Archive":
            archive_query = "collection:prelinger AND mediatype:movies"
            if query.strip():
                archive_query += f" AND ({query.strip()})"
            response = requests.get(
                "https://archive.org/advancedsearch.php",
                params={
                    "q": archive_query,
                    "fl[]": ["identifier", "title", "creator", "date", "licenseurl"],
                    "rows": page_size,
                    "page": offset // max(page_size, 1) + 1,
                    "output": "json",
                },
                headers=headers,
                timeout=(4, 12),
            )
            response.raise_for_status()
            payload = response.json().get("response", {})
            documents = payload.get("docs", [])
            items = []
            for document in documents:
                identifier = document.get("identifier")
                if not identifier:
                    continue
                license_url = MediaServices.source_text(document.get("licenseurl"))
                items.append({
                    "id": identifier,
                    "source_id": identifier,
                    "source": source,
                    "title": MediaServices.source_text(document.get("title"), identifier),
                    "creator": MediaServices.source_text(
                        document.get("creator"), "Online media"
                    ),
                    "webpage_url": f"https://archive.org/details/{quote(identifier, safe='')}",
                    "thumbnail": f"https://archive.org/services/img/{quote(identifier, safe='')}",
                    "license_url": license_url,
                    "license": MediaServices.license_label(license_url),
                    "download_allowed": MediaServices.is_open_download_license(
                        MediaServices.license_label(license_url), license_url
                    ),
                    "online": True,
                })
            total = int(payload.get("numFound", 0) or 0)
            return items, offset + len(items) < total

        if source == "Wikimedia Commons":
            response = requests.get(
                "https://commons.wikimedia.org/w/api.php",
                params={
                    "action": "query",
                    "generator": "search",
                    "gsrsearch": query,
                    "gsrnamespace": 6,
                    "gsrlimit": page_size,
                    "gsroffset": offset,
                    "prop": "imageinfo",
                    "iiprop": "url|mime|extmetadata|mediatype",
                    "iiurlwidth": 320,
                    "format": "json",
                    "formatversion": 2,
                },
                headers=headers,
                timeout=(4, 12),
            )
            response.raise_for_status()
            payload = response.json()
            pages = payload.get("query", {}).get("pages", [])
            items = []
            for page in pages:
                image_info = (page.get("imageinfo") or [{}])[0]
                mime_type = image_info.get("mime", "")
                if not mime_type.startswith(("video/", "audio/")):
                    continue
                metadata = image_info.get("extmetadata", {})
                license_short = re.sub(
                    r"<[^>]*>", "", metadata.get("LicenseShortName", {}).get("value", "")
                ).strip()
                license_url = MediaServices.source_text(
                    metadata.get("LicenseUrl", {}).get("value", "")
                )
                creator = html.unescape(re.sub(
                    r"<[^>]*>",
                    "",
                    MediaServices.source_text(
                        metadata.get("Artist", {}).get("value", ""),
                        "Online media",
                    ),
                )).strip() or "Online media"
                media_url = image_info.get("url")
                if not media_url:
                    continue
                source_title = page.get("title") or "Online media"
                items.append({
                    "id": source_title,
                    "source_id": source_title,
                    "source": source,
                    "title": source_title.removeprefix("File:"),
                    "creator": creator,
                    "webpage_url": image_info.get("descriptionurl") or media_url,
                    "thumbnail": image_info.get("thumburl"),
                    "stream_url": media_url,
                    "download_url": media_url,
                    "extension": Path(urlparse(media_url).path).suffix.lower(),
                    "license": license_short,
                    "license_url": license_url,
                    "download_allowed": MediaServices.is_open_download_license(
                        license_short, license_url
                    ),
                    "online": True,
                })
            continuation = payload.get("continue", {}).get("gsroffset")
            return items, continuation is not None

        if source == "PeerTube":
            response = requests.get(
                f"{instance_url}/api/v1/videos",
                params={
                    "search": query,
                    "count": page_size,
                    "start": offset,
                    "sort": "-publishedAt",
                    "isLive": "false",
                },
                headers=headers,
                timeout=(4, 12),
            )
            response.raise_for_status()
            payload = response.json()
            items = []
            for video in payload.get("data", []):
                video_uuid = video.get("uuid")
                if not video_uuid:
                    continue
                files = video.get("files") or []
                selected_file = max(
                    files,
                    key=lambda entry: (entry.get("resolution") or {}).get("id", 0),
                    default={},
                )
                stream_url = selected_file.get("fileUrl") or selected_file.get("fileDownloadUrl")
                if not stream_url:
                    playlists = video.get("streamingPlaylists") or []
                    stream_url = next(
                        (
                            playlist.get("playlistUrl")
                            for playlist in playlists
                            if playlist.get("playlistUrl")
                        ),
                        None,
                    )
                if stream_url:
                    stream_url = urljoin(instance_url + "/", stream_url)
                download_url = (
                    selected_file.get("fileDownloadUrl")
                    or selected_file.get("fileUrl")
                )
                if download_url:
                    download_url = urljoin(instance_url + "/", download_url)
                license_value = (video.get("licence") or {}).get("label", "")
                license_label = MediaServices.peertube_license_label(license_value)
                thumbnail = video.get("thumbnailPath")
                if thumbnail:
                    thumbnail = urljoin(instance_url + "/", thumbnail)
                page_url = video.get("url") or urljoin(
                    instance_url + "/", f"videos/watch/{video_uuid}"
                )
                items.append({
                    "id": video_uuid,
                    "source_id": video_uuid,
                    "source": source,
                    "instance_url": instance_url,
                    "title": video.get("name") or "Online video",
                    "creator": (video.get("account") or {}).get("displayName")
                    or (video.get("channel") or {}).get("displayName")
                    or "Online media",
                    "webpage_url": page_url,
                    "thumbnail": thumbnail,
                    "stream_url": stream_url,
                    "download_url": download_url,
                    "extension": Path(urlparse(download_url or "").path).suffix.lower(),
                    "duration": video.get("duration"),
                    "license": license_label or license_value,
                    "download_allowed": MediaServices.is_open_download_license(
                        license_label, license_value
                    ),
                    "online": True,
                })
            total = int(payload.get("total", 0) or 0)
            return items, offset + len(payload.get("data", [])) < total

        raise ValueError(f"Unsupported media source: {source}")


    @staticmethod
    def format_duration(value):
        try:
            seconds = int(value)
        except (TypeError, ValueError):
            return ""
        hours, remainder = divmod(seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes:02d}:{seconds:02d}"


    @staticmethod
    def parse_duration_seconds(value):
        if isinstance(value, bool):
            return None
        if isinstance(value, (int, float)):
            seconds = float(value)
        else:
            text = MediaServices.source_text(value)
            if not text:
                return None
            parts = text.split(":")
            try:
                if len(parts) == 1:
                    seconds = float(parts[0])
                elif len(parts) <= 3:
                    seconds = sum(
                        float(part) * (60 ** position)
                        for position, part in enumerate(reversed(parts))
                    )
                else:
                    return None
            except ValueError:
                return None
        if not math.isfinite(seconds) or seconds <= 0:
            return None
        return int(round(seconds))


    @staticmethod
    def find_download_thumbnail(media_path):
        image_extensions = {".jpg", ".jpeg", ".png", ".webp"}
        try:
            return next(
                candidate
                for candidate in media_path.parent.glob(f"{media_path.stem}.*")
                if candidate.suffix.lower() in image_extensions
            )
        except StopIteration:
            return None


    @staticmethod
    def read_video_duration_with_ffprobe(path, ffprobe_path=None):
        ffprobe = (
            Path(ffprobe_path)
            if ffprobe_path is not None
            else BASE_DIR / "ffprobe.exe"
        )
        tool_name = (
            str(ffprobe)
            if ffprobe_path is not None
            else "ffprobe.exe"
        )
        if ffprobe.is_file() and media_tool_available(tool_name):
            try:
                result = run_media_tool(
                    [
                        str(ffprobe),
                        "-v",
                        "error",
                        "-show_entries",
                        "format=duration",
                        "-of",
                        "default=noprint_wrappers=1:nokey=1",
                        str(path),
                    ],
                    timeout=5,
                )
                seconds = (
                    float(result.stdout.strip())
                    if result.returncode == 0 else 0
                )
                if seconds > 0:
                    return int(seconds * 1000)
            except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
                logging.debug(
                    "ffprobe couldn't read duration for %s: %s",
                    path,
                    exc,
                )

        try:
            audio = read_media_metadata(path)
            duration = getattr(getattr(audio, "info", None), "length", 0)
            return int(duration * 1000) if duration and duration > 0 else None
        except (MediaMetadataError, OSError, TypeError, ValueError) as exc:
            logging.debug(
                "Tinytag couldn't read video duration for %s: %s",
                path,
                exc,
            )
            return None


    @staticmethod
    def extract_playlist_album_artwork(path):
        audio = read_media_metadata(path)
        if audio is None:
            return None

        pictures = list(getattr(audio, "pictures", []) or [])
        tags = getattr(audio, "tags", None)
        if tags:
            for key, value in tags.items():
                values = value if isinstance(value, (list, tuple)) else [value]
                key_name = str(key).casefold()
                for candidate in values:
                    data = getattr(candidate, "data", None)
                    if data:
                        pictures.append(candidate)
                    elif key_name == "metadata_block_picture" and isinstance(candidate, str):
                        try:
                            data = base64.b64decode(candidate, validate=True)
                        except (ValueError, TypeError):
                            continue
                        if data:
                            return data
                    elif key_name == "coverart" and isinstance(candidate, str):
                        try:
                            data = base64.b64decode(candidate, validate=True)
                        except (ValueError, TypeError):
                            continue
                        if data:
                            return data
                    elif key_name in {"coverart", "covr"} and isinstance(
                        candidate, (bytes, bytearray)
                    ):
                        return bytes(candidate)

        if pictures:
            front_cover = next(
                (picture for picture in pictures if getattr(picture, "type", None) == 3),
                pictures[0],
            )
            return front_cover.data
        return None


    @staticmethod
    def music_tag_value(tags, name):
        value = tags.get(name) if tags else None
        if isinstance(value, (list, tuple)):
            value = value[0] if value else None
        return str(value).strip() if value else ""


    @staticmethod
    def get_archive_media_file(item):
        identifier = item.get("source_id") or item.get("id")
        if not identifier:
            raise ValueError("Internet Archive item is missing its identifier.")
        response = requests.get(
            f"https://archive.org/metadata/{quote(str(identifier), safe='')}",
            headers={"User-Agent": "KielPlay/1.0"},
            timeout=(4, 15),
        )
        response.raise_for_status()
        payload = response.json()
        metadata = payload.get("metadata") or {}
        files = payload.get("files") or []
        candidates = [
            entry for entry in files
            if Path(entry.get("name", "")).suffix.lower() in SUPPORTED_MEDIA_EXTENSIONS
        ]
        if not candidates:
            raise RuntimeError("Internet Archive has no supported audio or video file for this item.")
        extension_priority = {
            ".mp4": 20, ".mkv": 18, ".webm": 17, ".m4v": 16, ".mov": 15,
            ".mp3": 10, ".m4a": 9, ".wav": 8, ".flac": 8, ".ogg": 7,
        }
        selected = max(
            candidates,
            key=lambda entry: (
                extension_priority.get(Path(entry.get("name", "")).suffix.lower(), 0),
                int(entry.get("size", 0) or 0),
            ),
        )
        duration_seconds = MediaServices.parse_duration_seconds(
            metadata.get("runtime")
        )
        if duration_seconds is None:
            duration_seconds = MediaServices.parse_duration_seconds(
                selected.get("length")
            )
        filename = selected.get("name")
        if not filename:
            raise RuntimeError("Internet Archive returned a file without a name.")
        license_url = MediaServices.source_text(
            metadata.get("licenseurl") or item.get("license_url")
        )
        license_name = MediaServices.license_label(license_url)
        return {
            "url": (
                f"https://archive.org/download/{quote(str(identifier), safe='')}/"
                f"{quote(filename, safe='')}"
            ),
            "download_url": (
                f"https://archive.org/download/{quote(str(identifier), safe='')}/"
                f"{quote(filename, safe='')}"
            ),
            "filename": filename,
            "extension": Path(filename).suffix.lower(),
            "duration_seconds": duration_seconds,
            "license": license_name,
            "license_url": license_url,
            "download_allowed": MediaServices.is_open_download_license(
                license_name, license_url
            ),
        }


    @staticmethod
    def get_peertube_media_file(item):
        instance_url = item.get("instance_url")
        video_id = item.get("source_id") or item.get("id")
        video = item
        if instance_url and video_id and not item.get("stream_url"):
            response = requests.get(
                f"{instance_url}/api/v1/videos/{quote(str(video_id), safe='')}",
                headers={"User-Agent": "KielPlay/1.0"},
                timeout=(4, 12),
            )
            response.raise_for_status()
            video = response.json()
        files = video.get("files") or []
        selected_file = max(
            files,
            key=lambda entry: (entry.get("resolution") or {}).get("id", 0),
            default={},
        )
        stream_url = selected_file.get("fileUrl") or selected_file.get("fileDownloadUrl")
        if not stream_url:
            playlists = video.get("streamingPlaylists") or []
            stream_url = next(
                (
                    playlist.get("playlistUrl")
                    for playlist in playlists
                    if playlist.get("playlistUrl")
                ),
                None,
            )
        if not stream_url:
            stream_url = item.get("stream_url")
        if not stream_url:
            raise RuntimeError("PeerTube did not provide a progressive media file.")
        stream_url = urljoin((instance_url or item.get("instance_url", "")) + "/", stream_url)
        download_url = (
            selected_file.get("fileDownloadUrl")
            or selected_file.get("fileUrl")
            or item.get("download_url")
        )
        if download_url:
            download_url = urljoin((instance_url or item.get("instance_url", "")) + "/", download_url)
        license_value = (video.get("licence") or {}).get("label", item.get("license", ""))
        license_name = MediaServices.peertube_license_label(license_value)
        return {
            "url": stream_url,
            "download_url": download_url,
            "extension": Path(urlparse(download_url or stream_url).path).suffix.lower(),
            "license": license_name,
            "license_url": "",
            "download_allowed": MediaServices.is_open_download_license(license_name),
        }


