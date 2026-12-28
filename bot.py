#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""🤖 بوت مانجا — SQLite + img2pdf + روابط هدايا + مشاركة (نهائي)"""

import sys, subprocess, importlib.util, json, os, re, io, math, time, sqlite3, secrets, base64, zlib, hashlib, html
import asyncio, aiohttp
import zipfile, threading, tempfile, shutil
from datetime import datetime
from types import SimpleNamespace
from urllib.parse import quote, urljoin, unquote
from aiogram3_runtime import LegacyFilters as filters, make_legacy_app, make_inline_keyboard, create_bot, as_input_file
import signal

# Shared limit for concurrent manga image downloads.
_GLOBAL_IMAGE_DOWNLOAD_SEMAPHORE = None

# Load .env before reading any service configuration.
def _load_env_file_early():
    env_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    try:
        with open(env_file, "r", encoding="utf-8") as stream:
            for raw in stream:
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("export "):
                    line = line[7:].lstrip()
                if "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key, value = key.strip(), value.strip()
                if not key or not key.replace("_", "").isalnum():
                    continue
                if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                    value = value[1:-1]
                os.environ.setdefault(key, value)
    except FileNotFoundError:
        pass

_load_env_file_early()

from aiogram.types import InlineKeyboardButton as _TelegramInlineKeyboardButton
from telethon import TelegramClient, Button as TelethonButton
InlineKeyboardMarkup = make_inline_keyboard

BUTTON_CATALOG = {}

# Add a clear icon to any inline button label that does not already contain one.
def InlineKeyboardButton(text, *args, **kwargs):
    label = str(text).strip()
    if args and "callback_data" not in kwargs:
        kwargs["callback_data"] = args[0]
    callback = str(kwargs.get("callback_data") or "")
    if callback:
        BUTTON_CATALOG[callback] = label
    # The key includes the visible label as well as callback_data. This lets
    # buttons that share a callback but have different labels keep separate colors.
    # Give icon-only controls an action word so buttons are never emoji-only.
    if label in ("🔙", "⬅️", "➡️", "❌", "✅", "📋", "🔄", "⚙️", "🖼️", "📭"):
        label = {"🔙":"⬅️ رجوع", "⬅️":"⬅️ السابق", "➡️":"➡️ التالي", "❌":"❌ إغلاق",
                 "✅":"✅ تأكيد", "📋":"📋 عرض القائمة", "🔄":"🔄 تحديث",
                 "⚙️":"⚙️ إدارة", "🖼️":"🖼️ الصور", "📭":"📭 لا توجد عناصر"}[label]
    # Other emoji-only labels (for example 💰 or ⏰) receive a verb based on their action.
    if not any(ch.isalnum() or "\u0600" <= ch <= "\u06FF" for ch in label):
        if "close" in callback: action = "إغلاق"
        elif "back" in callback or "panel" in callback: action = "رجوع"
        elif "del" in callback or "remove" in callback: action = "حذف"
        elif "edit" in callback or "set" in callback: action = "تعديل"
        elif "add" in callback: action = "إضافة"
        elif "list" in callback: action = "عرض القائمة"
        elif "stats" in callback: action = "الإحصائيات"
        elif "refresh" in callback: action = "تحديث"
        elif "share" in callback: action = "مشاركة"
        elif "gift" in callback: action = "إدارة الهدية"
        elif "reward" in callback: action = "المكافآت"
        else: action = "فتح"
        label = f"{label} {action}"
    has_icon = any(ord(ch) >= 0x1F000 or ord(ch) in (0x2190, 0x2192, 0x21A9, 0x21AA, 0x23F0, 0x23F3, 0x25B6, 0x25C0, 0x2600, 0x2601, 0x2611, 0x2620, 0x263A, 0x2640, 0x2642, 0x2665, 0x267B, 0x2699, 0x26A0, 0x2705, 0x2709, 0x2714, 0x274C, 0x274E, 0x2753, 0x2754, 0x2755, 0x2757, 0x2795, 0x2796, 0x2797, 0x27A1, 0x27B0, 0x27BF) for ch in label)
    if not has_icon:
        lower = label.casefold()
        icon = "🔙" if any(x in lower for x in ("رجوع", "السابق", "عودة")) else "🏠" if any(x in lower for x in ("الرئيسية", "الرئيس", "home")) else "🔍" if any(x in lower for x in ("بحث", "search")) else "📚" if any(x in lower for x in ("مانجا", "فصول", "مصادر", "manga", "chapter")) else "⚙️" if any(x in lower for x in ("إعداد", "ادمن", "إدارة", "admin")) else "📌"
        label = f"{icon} {label}"
    # aiogram 3 uses keyword-only Pydantic model fields; the legacy
    # wrapper accepts Pyrogram-style positional callback_data/url arguments.
    if args:
        if len(args) > 2:
            raise TypeError("InlineKeyboardButton accepts at most text, callback_data, url")
        if len(args) >= 1:
            kwargs.setdefault("callback_data", args[0])
        if len(args) == 2:
            kwargs.setdefault("url", args[1])
    if "style" not in kwargs and callback:
        action = callback.casefold()
        colors = settings.get("button_colors", {}) if isinstance(globals().get("settings"), dict) else {}
        # Source colors are selected by the visible source name.
        # Navigation colors are selected by the visible button label.
        lower_label = label.casefold()
        if action.startswith("pdfnav_prev_"):
            group = "primary"
        elif action.startswith("pdfnav_next_"):
            group = "danger"
        elif action.startswith("pdfmerge_next_"):
            group = "success"
        elif action.startswith("pdfmerge_range_"):
            group = "primary"
        elif action.startswith("sel_") or action.startswith("mrg_") or "merge" in action:
            group = "success"
        elif action.startswith(("src_", "latest_src_")):
            if "mangalik" in lower_label or "مانجا ليك" in lower_label:
                group = "danger"
            elif "azora" in lower_label or "ازورا" in lower_label:
                group = "primary"
            else:
                group = "success"
        elif action.startswith(("pg_", "cat_pg_")) or action.startswith(("f_", "l_")):
            if "السابق" in lower_label or "أول فصل" in lower_label:
                group = "primary"
            elif "التالي" in lower_label or "آخر فصل" in lower_label:
                group = "danger"
            else:
                group = "primary"
        elif any(x in action for x in ("close", "cancel", "delete", "remove", "ban", "complaint", "reset", "unban")):
            group = "danger"
        elif any(x in action for x in ("search", "latest", "source", "chapter", "download", "genre", "category", "fav", "confirm", "check_sub", "gift_claim")):
            group = "success"
        else:
            group = "primary"
        kwargs["style"] = colors.get(group, group) if isinstance(colors, dict) else group
    return _TelegramInlineKeyboardButton(text=label, **kwargs)

from aiogram.enums import ChatMemberStatus
from aiogram.types import WebAppInfo
# Remote Telegram Mini App reader (separate Railway service).
READER_SERVICE_URL = os.getenv("READER_SERVICE_URL", "https://manga-telegram-reader-production.up.railway.app").strip().rstrip("/")

async def create_remote_read_session(user_id, source_id, chapters, title):
    """Prepare one or more chapters and create an authenticated reader session."""
    api_key = os.getenv("READER_API_KEY", "").strip()
    service_url = READER_SERVICE_URL.rstrip("/")
    if not service_url.startswith("https://"):
        raise RuntimeError("READER_SERVICE_URL must be HTTPS")
    if not api_key:
        raise RuntimeError("READER_API_KEY is not configured")

    source_id = str(source_id or "").strip()
    if not source_id:
        raise RuntimeError("reader source_id is empty")

    selected = list(chapters or [])
    if not selected or len(selected) > 100:
        raise RuntimeError("عدد الفصول يجب أن يكون بين 1 و100")

    # Validate the source before starting image extraction. This makes source
    # registration errors explicit instead of failing later with an unclear error.
    try:
        api = await asyncio.to_thread(get_source, source_id)
    except Exception as exc:
        raise RuntimeError(f"reader source initialization failed ({source_id}): {type(exc).__name__}: {exc}") from exc

    semaphore = asyncio.Semaphore(3)

    async def prepare(index, chapter):
        if isinstance(chapter, dict):
            # Normalize provider metadata to JSON-safe primitive values. Some
            # adapters attach custom objects that aiohttp cannot serialize.
            try:
                chapter_meta = json.loads(json.dumps(chapter, ensure_ascii=False, default=str))
            except Exception as exc:
                raise RuntimeError(f"chapter {index + 1} metadata is not serializable: {exc}") from exc
        else:
            chapter_meta = {"url": str(chapter)}

        async with semaphore:
            try:
                urls = await api.get_chapter_images_async(chapter)
            except Exception as exc:
                label = str(chapter.get("display_text") or chapter.get("title") or index + 1) if isinstance(chapter, dict) else str(index + 1)
                raise RuntimeError(f"image extraction failed for chapter {label}: {type(exc).__name__}: {exc}") from exc

        safe_urls = []
        for url in (urls or []):
            if not isinstance(url, str):
                continue
            value = url.strip()
            if value.startswith("https://") and value not in safe_urls:
                safe_urls.append(value)

        if not safe_urls:
            label = str(chapter.get("display_text") or chapter.get("title") or index + 1) if isinstance(chapter, dict) else str(index + 1)
            raise RuntimeError(f"لم يتم العثور على روابط HTTPS لصور الفصل {label}")

        label = str(
            chapter.get("display_text") or chapter.get("number")
            or chapter.get("title") or f"Chapter {index + 1}"
        ) if isinstance(chapter, dict) else f"Chapter {index + 1}"
        return {
            "title": label[:80],
            "images": safe_urls,
            "source_id": source_id,
            "chapter": chapter_meta,
        }

    prepared = await asyncio.gather(*[
        prepare(i, chapter) for i, chapter in enumerate(selected)
    ])
    total_images = sum(len(ch["images"]) for ch in prepared)
    if total_images > 3000:
        raise RuntimeError(f"عدد الصور كبير جداً ({total_images})؛ الحد الأقصى 3000 صورة للجلسة")

    payload = {
        "user_id": int(user_id),
        "title": str(title or "Manga")[:160],
        "chapters": prepared,
    }
    timeout = aiohttp.ClientTimeout(total=180, connect=15, sock_read=45)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(
                f"{service_url}/api/internal/sessions",
                json=payload,
                headers={"X-Reader-Key": api_key, "Accept": "application/json"},
            ) as response:
                raw_body = await response.text()
                try:
                    data = json.loads(raw_body) if raw_body else {}
                except (TypeError, json.JSONDecodeError):
                    data = {}
                if response.status != 200:
                    detail = data.get("error") if isinstance(data, dict) else None
                    # Keep response details in VPS logs; never log the API key or
                    # the full payload (which contains private image/session data).
                    print(
                        f"[Mini App] reader API rejected session: HTTP {response.status}; "
                        f"body={raw_body[:1200]!r}; source={source_id}; "
                        f"chapters={len(prepared)}; images={total_images}",
                        flush=True,
                    )
                    raise RuntimeError(
                        f"Reader service HTTP {response.status}: "
                        f"{detail or 'تعذر إنشاء جلسة القراءة'}"
                    )
    except asyncio.TimeoutError as exc:
        raise RuntimeError("انتهت مهلة الاتصال بخدمة القارئ") from exc
    except aiohttp.ClientError as exc:
        raise RuntimeError(f"تعذر الاتصال بخدمة القارئ: {type(exc).__name__}: {exc}") from exc

    url = data.get("url") if isinstance(data, dict) else None
    if not isinstance(url, str) or not url.startswith("https://"):
        raise RuntimeError(f"خدمة القارئ لم تُرجع رابطاً صالحاً (response keys: {list(data) if isinstance(data, dict) else 'non-json'})")
    return url

import gc

import gc

# ===== BEGIN MERGED MANGA API MODULE =====
# -*- coding: utf-8 -*-
"""Client for the PixelFlow Manga Engine API + local PDF assembly."""
import asyncio
import json
import re
import urllib.parse
import urllib.request
import urllib.error
import random
from io import BytesIO

API = "https://pixelflow-callback-harbor.lovable.app/api/public/manga"
API_IMAGE = "https://pixelflow-callback-harbor.lovable.app/api/public/image"
_SOURCE_CACHE = []
_SOURCE_CODES = {"mangalik": "m", "mesh": "e", "azora": "a", "lavascans": "l"}

# Reuse one keep-alive connection pool for PixelFlow API calls instead of
# creating and tearing down a TCP session for every chapter request.
_PIXELFLOW_HTTP_SESSION = None
_PIXELFLOW_SESSION_LOCK = asyncio.Lock()


async def _get_pixelflow_http_session():
    global _PIXELFLOW_HTTP_SESSION
    if _PIXELFLOW_HTTP_SESSION is not None and not _PIXELFLOW_HTTP_SESSION.closed:
        return _PIXELFLOW_HTTP_SESSION
    async with _PIXELFLOW_SESSION_LOCK:
        if _PIXELFLOW_HTTP_SESSION is None or _PIXELFLOW_HTTP_SESSION.closed:
            connector = aiohttp.TCPConnector(
                limit=32, limit_per_host=16, ttl_dns_cache=300,
                keepalive_timeout=60, enable_cleanup_closed=True,
            )
            timeout = aiohttp.ClientTimeout(total=60, connect=8, sock_read=45)
            _PIXELFLOW_HTTP_SESSION = aiohttp.ClientSession(
                timeout=timeout,
                connector=connector,
                headers={
                    "User-Agent": "Mozilla/5.0 MangaVirus",
                    "Accept": "application/json",
                },
            )
    return _PIXELFLOW_HTTP_SESSION


async def close_pixelflow_http_session():
    global _PIXELFLOW_HTTP_SESSION
    session = _PIXELFLOW_HTTP_SESSION
    _PIXELFLOW_HTTP_SESSION = None
    if session is not None and not session.closed:
        await session.close()

# Successful GET responses are cached by action + complete URL.
_API_RESPONSE_CACHE = {}
_API_CACHE_LOCK = threading.RLock()
_API_CACHE_TTL = {
    "sources": 30, "latest": 300, "search": 90,
    "genres": 3600, "genre-manga": 300, "details": 1800,
}
_API_CACHE_MAX_ITEMS = 1500

def _api_cache_get(key):
    now = time.time()
    with _API_CACHE_LOCK:
        entry = _API_RESPONSE_CACHE.get(key)
        if not entry:
            return None
        expires_at, value = entry
        if expires_at <= now:
            _API_RESPONSE_CACHE.pop(key, None)
            return None
        return json.loads(json.dumps(value, ensure_ascii=False))

def _api_cache_set(key, value, ttl):
    if not ttl:
        return
    now = time.time()
    with _API_CACHE_LOCK:
        for old_key in [k for k, (expiry, _) in _API_RESPONSE_CACHE.items() if expiry <= now]:
            _API_RESPONSE_CACHE.pop(old_key, None)
        if len(_API_RESPONSE_CACHE) >= _API_CACHE_MAX_ITEMS:
            oldest = min(_API_RESPONSE_CACHE, key=lambda k: _API_RESPONSE_CACHE[k][0])
            _API_RESPONSE_CACHE.pop(oldest, None)
        _API_RESPONSE_CACHE[key] = (
            now + ttl, json.loads(json.dumps(value, ensure_ascii=False))
        )

def clear_api_cache(action=None):
    with _API_CACHE_LOCK:
        if action is None:
            _API_RESPONSE_CACHE.clear()
        else:
            prefix = str(action) + "|"
            for key in list(_API_RESPONSE_CACHE):
                if key.startswith(prefix):
                    _API_RESPONSE_CACHE.pop(key, None)

def _request(action, params=None, payload=None, use_cache=True):
    if payload is None:
        q = {"action": action}
        q.update(params or {})
        url = API + "?" + urllib.parse.urlencode(q)
        data = None
        headers = {"User-Agent": "Mozilla/5.0 MangaVirus", "Accept": "application/json"}
        cache_key = str(action) + "|" + url
        ttl = _API_CACHE_TTL.get(str(action), 0)
        if use_cache and ttl:
            cached = _api_cache_get(cache_key)
            if cached is not None:
                return cached
    else:
        cache_key = None
        ttl = 0
        body = {"action": action}
        body.update(payload)
        url = API
        data = json.dumps(body).encode("utf-8")
        headers = {"User-Agent": "Mozilla/5.0 MangaVirus", "Content-Type": "application/json", "Accept": "application/json"}

    # Retry only temporary gateway/rate-limit/network failures. Do not hide permanent 4xx errors.
    last_error = None
    for attempt in range(4):
        req = urllib.request.Request(url, data=data, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=45) as response:
                raw = response.read()
            result = json.loads(raw.decode("utf-8"))
            if isinstance(result, dict) and result.get("error"):
                raise RuntimeError(str(result.get("error"))[:250])
            if cache_key is not None and use_cache and ttl:
                _api_cache_set(cache_key, result, ttl)
            return result
        except urllib.error.HTTPError as exc:
            last_error = exc
            try:
                detail = exc.read(500).decode("utf-8", errors="replace").strip()
            except Exception:
                detail = ""
            if exc.code not in (429, 500, 502, 503, 504) or attempt == 3:
                raise RuntimeError(
                    f"PixelFlow API HTTP {exc.code} for action={action}: {detail or exc.reason}"
                ) from exc
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            last_error = exc
            if attempt == 3:
                raise
        time.sleep(min(2 ** attempt, 8) + random.uniform(0, 0.5))
    raise RuntimeError(f"API request failed: {last_error}")

def get_sources(force=False):
    global _SOURCE_CACHE
    raw = _request("sources", use_cache=not force)
    items = raw.get("sources", []) if isinstance(raw, dict) else []
    _SOURCE_CACHE = [dict(x) for x in items if isinstance(x, dict) and x.get("enabled") is True and x.get("id")]
    return [dict(x) for x in _SOURCE_CACHE]

def source_code(source_id):
    source_id = str(source_id)
    if source_id in _SOURCE_CODES:
        return _SOURCE_CODES[source_id]
    # Stable short IDs let any API-registered source use chapter/navigation
    # callbacks without adding its ID to this bot's source-code table.
    code = hashlib.sha256(source_id.encode("utf-8")).hexdigest()[:8]
    _SOURCE_CODES[source_id] = code
    return code

def source_from_code(code):
    token = str(code)
    source_ids = get_source_ids()
    # Accept old messages that still carry the complete source ID.
    if token in source_ids:
        return token
    for source_id in source_ids:
        if source_code(source_id) == token:
            return source_id
    return None

def get_source_ids():
    return [str(x["id"]) for x in get_sources()]

def _items(obj, keys=("results", "items", "mangas", "chapters")):
    if not isinstance(obj, dict):
        return obj if isinstance(obj, list) else []
    for key in keys:
        value = obj.get(key)
        if isinstance(value, list):
            return value
    data = obj.get("data")
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        return _items(data, keys)
    return []

def _cover_value(value):
    """Normalize cover values returned as URLs or nested image objects."""
    if isinstance(value, dict):
        for key in ("url", "src", "href", "original", "large", "full", "image", "cover"):
            candidate = value.get(key)
            if candidate:
                found = _cover_value(candidate)
                if found:
                    return found
        return None
    if isinstance(value, str):
        value = value.strip()
        if value.startswith(("https://", "http://", "//")):
            return "https:" + value if value.startswith("//") else value
    return None

def _extract_cover_url(*objects):
    keys = ("cover_url", "coverUrl", "cover_sd_url", "cover_image_url", "cover_image",
            "cover", "image_url", "image", "thumbnail_url", "thumbnail", "thumb",
            "poster", "featured_image", "manga_cover")
    for obj in objects:
        if not isinstance(obj, dict):
            continue
        for key in keys:
            candidate = _cover_value(obj.get(key))
            if candidate:
                return candidate
        for nested_key in ("manga", "data", "metadata", "images", "media"):
            nested = obj.get(nested_key)
            if isinstance(nested, dict):
                candidate = _extract_cover_url(nested)
                if candidate:
                    return candidate
    return None

def _manga(item):
    if isinstance(item, (list, tuple)):
        vals = list(item) + ["", ""]
        return {"title": str(vals[0]), "url": vals[1], "id": str(vals[2] or vals[1] or vals[0])}
    if not isinstance(item, dict):
        return {}
    url = item.get("url") or item.get("manga_url") or item.get("link") or item.get("href")
    ident = item.get("id") or item.get("slug") or url
    return dict(item, title=str(item.get("title") or item.get("name") or "Manga"),
        url=url, id=str(ident or url or ""), cover_url=_extract_cover_url(item))

def _chapter(item, index):
    if isinstance(item, str):
        item = {"url": item, "title": f"Chapter {index + 1}"}
    if not isinstance(item, dict):
        return None
    url = item.get("url") or item.get("chapter_url") or item.get("link") or item.get("href")
    title = str(item.get("title") or item.get("name") or item.get("chapter") or item.get("number") or f"Chapter {index + 1}")
    number = str(item.get("number") or item.get("chapter_number") or item.get("num") or "")
    if not re.fullmatch(r"\d+(?:\.\d+)?", number):
        # Do not mistake relative publish times (e.g. "1 hour ago" / "ساعة واحدة")
        # for chapter numbers.
        time_label = re.search(
            r"\b(?:ago|hour|hours|minute|minutes|day|days|week|weeks|month|months|year|years)\b|"
            r"(?:منذ|ساعة|ساعات|دقيقة|دقائق|يوم|أيام|اسبوع|أسبوع|شهر|سنة)",
            title, re.IGNORECASE
        )
        match = re.search(r"(\d+(?:\.\d+)?)", title) if not time_label else None
        number = match.group(1) if match else ""
    return dict(item, url=url, id=str(item.get("id") or item.get("chapter_id") or url or index),
        title=title, number=number, num_str=number, display_text=number or title,
        is_numeric=bool(re.fullmatch(r"\d+(?:\.\d+)?", number)))

class MangaSource:
    def __init__(self, source_id):
        self.SOURCE = str(source_id)
        meta = next((x for x in get_sources() if str(x.get("id")) == self.SOURCE), None)
        if not meta:
            raise ValueError(f"مصدر غير متاح: {source_id}")
        self.NAME = str(meta.get("name") or self.SOURCE)
        self.BASE = str(meta.get("base_url") or "")
        self.H = {"User-Agent": "Mozilla/5.0"}

    def search(self, query, page=1):
        raw = _request("search", {"source": self.SOURCE, "q": query, "page": page})
        return [_manga(x) for x in _items(raw)]

    def get_latest_updates(self, page=1, force=False):
        raw = _request("latest", {"source": self.SOURCE, "page": page}, use_cache=not force)
        return [_manga(x) for x in _items(raw)]

    def get_genres(self):
        raw = _request("genres", {"source": self.SOURCE})
        out = []
        for x in _items(raw, ("results", "genres", "categories")):
            if isinstance(x, str):
                out.append((x, x))
            elif isinstance(x, dict):
                name = x.get("name") or x.get("title") or x.get("genre")
                slug = x.get("url") or x.get("genre_url") or x.get("slug") or x.get("id")
                if name and slug:
                    out.append((str(name), str(slug)))
        return out

    def get_manga_by_genre(self, slug, page=1):
        raw = _request("genre-manga", {"source": self.SOURCE, "genre_url": slug, "page": page})
        return [_manga(x) for x in _items(raw)]

    def get_details(self, manga_url):
        raw = _request("details", {"source": self.SOURCE, "url": str(manga_url)})
        info = raw.get("manga", raw) if isinstance(raw, dict) else {}
        if not isinstance(info, dict):
            return None
        chapters = info.get("chapters") or raw.get("chapters", []) if isinstance(raw, dict) else []
        info = dict(info)
        info["name"] = info.get("name") or info.get("title") or "Manga"
        info["title"] = info.get("title") or info["name"]
        info["cover_url"] = _extract_cover_url(info, raw)
        if info["cover_url"] and not info["cover_url"].startswith(("http://", "https://")):
            info["cover_url"] = urljoin(str(info.get("url") or manga_url), info["cover_url"])
        info["description"] = info.get("description") or info.get("story") or ""
        info["genres"] = info.get("genres") or []
        info["url"] = info.get("url") or str(manga_url)
        info["chapters"] = [c for i, x in enumerate(chapters or []) if (c := _chapter(x, i)) and c.get("url")]

        # MangaLik may expose its page's "إلغاء الرد" control as if it were a chapter.
        # Remove that UI artifact only for MangaLik; keep every real chapter intact.
        if self.SOURCE.lower() == "mangalik":
            def _is_reply_cancel_item(chapter):
                label = str(
                    chapter.get("title") or chapter.get("name")
                    or chapter.get("display_text") or ""
                ).strip().casefold()
                compact = re.sub(r"[\sـ]+", "", label)
                return compact in {
                    "إلغاءالرد", "الغاءالرد", "إلغاءرد", "الغاءرد",
                    "cancelreply", "cancelresponse",
                }
            info["chapters"] = [
                chapter for chapter in info["chapters"]
                if not _is_reply_cancel_item(chapter)
            ]
        return info

    def get_chapters(self, manga_url):
        info = self.get_details(manga_url)
        return (info or {}).get("chapters", [])

    def get_chapter_images(self, chapter):
        if isinstance(chapter, dict):
            chapter_url = chapter.get("url") or chapter.get("chapter_url")
        else:
            chapter_url = str(chapter)
        if not chapter_url or not chapter_url.startswith(("http://", "https://")):
            raise ValueError("رابط الفصل غير موجود")
        # The engine extracts the complete chapter, resizes/compresses it,
        # and returns ordered JPEG endpoint URLs. The bot only downloads them.
        raw = _request("convert", payload={"source": self.SOURCE, "chapter_url": chapter_url})
        images = raw.get("images", []) if isinstance(raw, dict) else []
        # The engine returns the processed image endpoint in "url".
        urls = [
            x.get("url")
            for x in images
            if isinstance(x, dict) and x.get("ok") and x.get("url")
        ]
        if not urls:
            errors = [x.get("error") for x in images if isinstance(x, dict) and x.get("error")]
            raise RuntimeError("تعذر تحميل صور صالحة للفصل" + (": " + "; ".join(errors[:2]) if errors else ""))
        return urls


    async def get_chapter_images_async(self, chapter):
        """Fetch processed chapter image URLs without blocking the bot event loop."""
        if isinstance(chapter, dict):
            chapter_url = chapter.get("url") or chapter.get("chapter_url")
        else:
            chapter_url = str(chapter)
        if not chapter_url or not chapter_url.startswith(("http://", "https://")):
            raise ValueError("رابط الفصل غير موجود")

        payload = {
            "action": "convert",
            "source": self.SOURCE,
            "chapter_url": chapter_url,
            "response_format": "urls",
        }
        last_error = None
        session = await _get_pixelflow_http_session()
        for attempt in range(3):
            try:
                async with session.post(API, json=payload) as response:
                    if response.status == 200:
                        raw = await response.json(content_type=None)
                        # Fast path: the engine's compact response is already an
                        # ordered list of strings. Keep the legacy shape as fallback.
                        urls = raw.get("urls") if isinstance(raw, dict) else None
                        if not isinstance(urls, list):
                            images = raw.get("images", []) if isinstance(raw, dict) else []
                            urls = [
                                item.get("url") for item in images
                                if isinstance(item, dict) and item.get("ok") and item.get("url")
                            ]
                        urls = [url for url in urls if isinstance(url, str) and url]
                        if urls:
                            return urls
                        errors = [
                            item.get("error") for item in raw.get("images", [])
                            if isinstance(item, dict) and item.get("error")
                        ] if isinstance(raw, dict) else []
                        raise RuntimeError(
                            "تعذر تحميل صور صالحة للفصل"
                            + (": " + "; ".join(errors[:2]) if errors else "")
                        )
                    body = (await response.text())[:250]
                    last_error = RuntimeError(f"PixelFlow API HTTP {response.status}: {body}")
                    if response.status not in (408, 425, 429, 500, 502, 503, 504):
                        raise last_error
            except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as exc:
                last_error = exc
            if attempt < 2:
                await asyncio.sleep(0.3 * (attempt + 1))
        raise RuntimeError(f"فشل الاتصال بمحرك PixelFlow: {last_error}") from last_error

    def get_cover_image(self, info):
        return (info or {}).get("cover_url")

async def _get_cached_bdf_cover(client):
    """Cache only the configured BDF cover on disk to avoid downloading it repeatedly."""
    file_id = settings.get("bdf_image") if isinstance(settings, dict) else None
    if not file_id or client is None:
        return None

    cache_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
    os.makedirs(cache_dir, exist_ok=True)
    cache_name = "bdf_cover_" + hashlib.sha256(str(file_id).encode("utf-8")).hexdigest()[:20] + ".img"
    cache_path = os.path.join(cache_dir, cache_name)

    try:
        if os.path.isfile(cache_path) and os.path.getsize(cache_path) > 100:
            with open(cache_path, "rb") as cached:
                return cached.read()

        downloaded = await client.download_media(file_id, in_memory=True)
        if not downloaded:
            return None
        if hasattr(downloaded, "getvalue"):
            blob = downloaded.getvalue()
        elif hasattr(downloaded, "read"):
            blob = downloaded.read()
        else:
            blob = b""
        if not blob or len(blob) <= 100:
            return None

        with open(cache_path, "wb") as cached:
            cached.write(blob)

        # Keep only the currently configured BDF cover cached.
        for name in os.listdir(cache_dir):
            if name.startswith("bdf_cover_") and name.endswith(".img") and name != cache_name:
                try:
                    os.remove(os.path.join(cache_dir, name))
                except OSError:
                    pass
        return blob
    except Exception:
        return None

async def create_pdf_from_images(urls, client=None, headers=None, concurrency=4, progress_callback=None, image_progress_callback=None, expected_chapters=None):
    """Download and validate every manga page with bounded aiohttp workers."""
    import aiohttp
    import img2pdf

    global _GLOBAL_IMAGE_DOWNLOAD_SEMAPHORE
    if _GLOBAL_IMAGE_DOWNLOAD_SEMAPHORE is None:
        _GLOBAL_IMAGE_DOWNLOAD_SEMAPHORE = asyncio.Semaphore(16)

    streaming_groups = hasattr(urls, "__aiter__")
    if streaming_groups:
        chapter_groups = None
        expected_images = 0
        chapter_total = max(1, int(expected_chapters or 1))
    else:
        if urls and isinstance(urls[0], (list, tuple)):
            chapter_groups = [list(group) for group in urls if group]
        else:
            chapter_groups = [list(urls or [])]
        chapter_groups = [[str(url) for url in group if url] for group in chapter_groups]
        chapter_groups = [group for group in chapter_groups if group]
        expected_images = sum(len(group) for group in chapter_groups)
        chapter_total = len(chapter_groups)
        if not expected_images:
            raise RuntimeError("لم يتم توفير أي روابط صور لإنشاء PDF")

    download_started = time.perf_counter()
    timeout = aiohttp.ClientTimeout(total=90, connect=15, sock_read=60)
    request_headers = dict(headers or {})
    request_headers.setdefault(
        "User-Agent",
        "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 Chrome/120.0.0.0 Mobile Safari/537.36"
    )
    request_headers.setdefault("Accept", "image/avif,image/webp,image/apng,image/*,*/*;q=0.8")
    connector = aiohttp.TCPConnector(
        limit=32, limit_per_host=12, ttl_dns_cache=600,
        keepalive_timeout=45, enable_cleanup_closed=True,
    )
    job_limit = asyncio.Semaphore(max(1, min(16, int(concurrency))))
    downloaded = []
    failures = []

    async with aiohttp.ClientSession(
        timeout=timeout, connector=connector, headers=request_headers,
        raise_for_status=False,
    ) as session:

        async def download_one(position, url, chapter_downloaded, chapter_number):
            per_request_headers = dict(request_headers)
            try:
                parsed_url = urllib.parse.urlsplit(url)
                original_url = urllib.parse.parse_qs(parsed_url.query).get("url", [None])[0]
                source_url = original_url or url
                source = urllib.parse.urlsplit(source_url)
                source_host = source.hostname
                if source_host:
                    if source_host.startswith("cdn."):
                        source_host = source_host[4:]
                    per_request_headers.setdefault(
                        "Referer", f"{source.scheme or 'https'}://{source_host}/"
                    )
            except (TypeError, ValueError):
                pass

            last_error = "unknown download error"
            async with job_limit:
                async with _GLOBAL_IMAGE_DOWNLOAD_SEMAPHORE:
                    for attempt in range(4):
                        try:
                            async with session.get(
                                url, headers=per_request_headers, allow_redirects=True
                            ) as response:
                                if response.status == 200:
                                    data = await response.read()
                                    if data and len(data) > 100:
                                        chapter_downloaded[position] = data
                                        return
                                    last_error = f"HTTP 200 but empty/too-small response ({len(data)} bytes)"
                                else:
                                    body = (await response.text(errors="replace"))[:180]
                                    last_error = f"HTTP {response.status}: {body}"
                                    if response.status not in (408, 425, 429, 500, 502, 503, 504):
                                        break
                                    retry_after = response.headers.get("Retry-After", "")
                                    try:
                                        delay = min(20.0, max(0.5, float(retry_after)))
                                    except (TypeError, ValueError):
                                        delay = min(8.0, 0.5 * (2 ** attempt))
                                    if attempt < 3:
                                        await asyncio.sleep(delay)
                                        continue
                        except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as exc:
                            last_error = f"{type(exc).__name__}: {exc}"
                        if attempt < 3:
                            await asyncio.sleep(min(8.0, 0.5 * (2 ** attempt)))

            failures.append({
                "chapter": chapter_number, "page": position + 1,
                "url": url, "error": last_error,
            })
            print(
                f"[PDF download] FAILED chapter={chapter_number} page={position + 1} "
                f"url={url} error={last_error}", flush=True,
            )

        async def download_one_chapter(chapter_index, chapter_urls):
            nonlocal expected_images
            chapter_urls = [str(url) for url in chapter_urls if url]
            if not chapter_urls:
                raise RuntimeError(f"الفصل {chapter_index} لا يحتوي على روابط صور")
            if streaming_groups:
                expected_images += len(chapter_urls)
            if progress_callback:
                result = progress_callback(chapter_index, chapter_total, chapter_index - 1)
                if asyncio.iscoroutine(result):
                    await result

            chapter_downloaded = [None] * len(chapter_urls)
            image_progress = {"done": 0}
            image_progress_lock = asyncio.Lock()
            queue = asyncio.Queue()
            for position, url in enumerate(chapter_urls):
                queue.put_nowait((position, url))
            worker_count = min(max(1, int(concurrency)), len(chapter_urls))

            async def worker():
                while True:
                    item = await queue.get()
                    try:
                        if item is None:
                            return
                        position, url = item
                        await download_one(position, url, chapter_downloaded, chapter_index)
                        if image_progress_callback:
                            async with image_progress_lock:
                                image_progress["done"] += 1
                                result = image_progress_callback(
                                    image_progress["done"], len(chapter_urls)
                                )
                                if asyncio.iscoroutine(result):
                                    await result
                    finally:
                        queue.task_done()

            workers = [asyncio.create_task(worker()) for _ in range(worker_count)]
            await queue.join()
            for _ in workers:
                queue.put_nowait(None)
            await asyncio.gather(*workers)
            downloaded.extend(chapter_downloaded)

            if progress_callback:
                result = progress_callback(chapter_index, chapter_total, chapter_index)
                if asyncio.iscoroutine(result):
                    await result

        if streaming_groups:
            chapter_index = 0
            async for chapter_urls in urls:
                chapter_index += 1
                await download_one_chapter(chapter_index, chapter_urls)
            if chapter_index != chapter_total:
                raise RuntimeError(
                    f"اكتمل تدفق {chapter_index} من أصل {chapter_total} فصول فقط"
                )
        else:
            for chapter_index, chapter_urls in enumerate(chapter_groups, start=1):
                await download_one_chapter(chapter_index, chapter_urls)

    download_elapsed = time.perf_counter() - download_started
    downloaded_count = sum(blob is not None for blob in downloaded)
    print(
        f"[PDF timing] download_seconds={download_elapsed:.2f} "
        f"images={downloaded_count}/{expected_images} chapters={chapter_total}",
        flush=True,
    )
    if failures or downloaded_count != expected_images:
        summary = (
            f"فشل تنزيل {len(failures)} من أصل {expected_images} صورة "
            f"(نجح {downloaded_count})."
        )
        print(f"[PDF download] INCOMPLETE: {summary}", flush=True)
        raise RuntimeError(summary + " لن يتم إنشاء PDF ناقص.")

    # Keep only a cheap file-signature check here. Running img2pdf once per
    # page duplicated the expensive parsing work before the final PDF assembly.
    valid = []
    for position, blob in enumerate(downloaded):
        supported = (
            blob.startswith(b"\xff\xd8\xff")
            or blob.startswith(b"\x89PNG\r\n\x1a\n")
            or blob.startswith((b"\x00\x00\x00\x0cjP  ", b"\xffO\xffQ"))
            or blob.startswith((b"II*\x00", b"MM\x00*"))
        )
        if not supported:
            raise RuntimeError(
                f"صيغة الصورة غير مدعومة أو الاستجابة ليست صورة: الصفحة {position + 1}"
            )
        valid.append(blob)

    if len(valid) != expected_images:
        raise RuntimeError(
            f"عدد الصور التي تم تنزيلها ({len(valid)}) لا يطابق العدد المطلوب ({expected_images})"
        )

    cover_blob = await _get_cached_bdf_cover(client)
    if cover_blob and (
        cover_blob.startswith(b"\xff\xd8\xff")
        or cover_blob.startswith(b"\x89PNG\r\n\x1a\n")
        or cover_blob.startswith((b"\x00\x00\x00\x0cjP  ", b"\xffO\xffQ"))
        or cover_blob.startswith((b"II*\x00", b"MM\x00*"))
    ):
        valid.insert(0, cover_blob)

    assembly_started = time.perf_counter()
    try:
        # img2pdf parsing/assembly is CPU-bound; keep it off the bot event loop.
        result = await asyncio.to_thread(
            img2pdf.convert,
            *(BytesIO(blob) for blob in valid),
            title="Manga Virus", author="Manga Virus Bot",
            creator="Manga Virus", producer="Manga Virus PDF Engine",
            subject="MANGA_VIRUS_ORIGINAL_V1",
            keywords=["MANGA_VIRUS_ORIGINAL_V1", "Manga Virus"],
        )
    except Exception as exc:
        print(f"[PDF assembly] FAILED: {type(exc).__name__}: {exc}", flush=True)
        raise RuntimeError(f"تعذر إنشاء ملف PDF: {exc}") from exc

    valid.clear()
    downloaded.clear()
    cover_blob = None
    buf = BytesIO(result)
    result = None
    buf.name = "manga.pdf"
    buf.seek(0)
    assembly_elapsed = time.perf_counter() - assembly_started
    print(
        f"[PDF timing] assembly_seconds={assembly_elapsed:.2f} "
        f"total_seconds={download_elapsed + assembly_elapsed:.2f}",
        flush=True,
    )
    print(
        f"[PDF assembly] SUCCESS pages={expected_images} "
        f"chapters={chapter_total} bytes={buf.getbuffer().nbytes}", flush=True,
    )
    return buf

async def download_images_parallel(urls, client=None, headers=None, concurrency=4, progress_callback=None, image_progress_callback=None, expected_chapters=None):
    return await create_pdf_from_images(
        urls, client=client, headers=headers, concurrency=concurrency,
        progress_callback=progress_callback,
        image_progress_callback=image_progress_callback,
        expected_chapters=expected_chapters,
    )

def get_source(source_id):
    """Return the API-backed adapter for one enabled manga source."""
    return MangaSource(source_id)


LATEST_PER_SOURCE = 10

def get_all_latest():
    """Return at most the 10 newest manga from each enabled source."""
    rows = []
    sources = get_sources()
    for source in sources:
        source_id = str(source.get("id") or "")
        if not source_id:
            continue
        try:
            api = MangaSource(source_id)
            # Source latest endpoints are already ordered newest-first.
            items = api.get_latest_updates(page=1)[:LATEST_PER_SOURCE]
            source_rows = []
            for item in items:
                title = str(item.get("title") or item.get("name") or "Manga")
                url = item.get("url") or item.get("manga_url") or item.get("link")
                if not url:
                    continue
                ident = str(item.get("id") or url)
                latest_chapter = (
                    item.get("latest_chapter")
                    or item.get("last_chapter")
                    or item.get("chapter")
                    or ""
                )
                source_rows.append((title, str(url), ident, str(latest_chapter), source_id))
            rows.extend(source_rows[:LATEST_PER_SOURCE])
        except Exception:
            # A failing source must not prevent other sources from returning results.
            continue
    return rows


# Backward-compatible class names; source discovery remains API-driven.
class StarzManga(MangaSource):
    def __init__(self): super().__init__("mangalik")
class MeshManga(MangaSource):
    def __init__(self): super().__init__("mesh")
class AzoraFly(MangaSource):
    def __init__(self): super().__init__("azora")
class LavaScans(MangaSource):
    def __init__(self): super().__init__("lava")
# ===== END MERGED MANGA API MODULE =====
PDF_MAX_CHAPTERS = 10

def install_package(p):
    try: subprocess.check_call([sys.executable,"-m","pip","install",p,"--quiet"]); return True
    except: return False
def ensure_installed(p):
    if importlib.util.find_spec(p) is None:
        install_package(p)
for pkg in ["aiogram","aiohttp","cloudscraper","python-dotenv","img2pdf"]:
    ensure_installed(pkg)

# Credentials are read from the local .env file; never commit real secrets.
BOT_TOKEN = os.getenv("BOT_TOKEN", "")
OWNER_ID = int(os.getenv("OWNER_ID", "0"))
if not BOT_TOKEN or not OWNER_ID:
    raise RuntimeError("Missing BOT_TOKEN or OWNER_ID in .env")

# Telethon MTProto uploader: direct Telegram uploads up to the bot-account limit.
API_ID = int(os.getenv("API_ID", "0") or 0)
API_HASH = os.getenv("API_HASH", "").strip()
_mtproto_client = None
_mtproto_lock = asyncio.Lock()


async def send_pdf_direct(chat_id, document, file_name, caption="", progress_message=None, reply_markup=None):
    """Upload PDFs through MTProto and attach inline buttons without Bot API size limits."""
    global _mtproto_client
    if not API_ID or not API_HASH:
        raise RuntimeError(
            "إعدادات الرفع المباشر ناقصة: أضف API_ID و API_HASH إلى ملف .env"
        )
    async with _mtproto_lock:
        if _mtproto_client is None:
            _mtproto_client = TelegramClient(
                "manga_virus_mtproto", API_ID, API_HASH,
                connection_retries=5, retry_delay=2,
                auto_reconnect=True, receive_updates=False,
            )
        if not _mtproto_client.is_connected():
            await _mtproto_client.connect()
        if not await _mtproto_client.is_user_authorized():
            await _mtproto_client.start(bot_token=BOT_TOKEN)

    if hasattr(document, "seek"):
        document.seek(0)
    try:
        document.name = file_name
    except Exception:
        pass

    loop = asyncio.get_running_loop()
    last_update = [0.0]

    async def update_progress(current, total):
        if not progress_message or not total:
            return
        percent = min(100, int(current * 100 / total))
        try:
            await progress_message.edit_text(
                f"📤 يتم رفع PDF إلى تيليجرام...\n\n"
                f"⚡ نسبة الإنجاز: {percent}%\n"
                f"📦 المرفوع: {current / (1024 * 1024):.1f} MB من {total / (1024 * 1024):.1f} MB",
                parse_mode=None,
            )
        except Exception:
            pass

    def progress_callback(current, total):
        if not progress_message or not total:
            return
        now = time.monotonic()
        percent = min(100, int(current * 100 / total))
        if percent < 5 or (percent < 100 and now - last_update[0] < 3):
            return
        last_update[0] = now
        loop.call_soon_threadsafe(
            lambda: asyncio.create_task(update_progress(current, total))
        )

    telethon_buttons = None
    if reply_markup is not None:
        telethon_buttons = []
        for row in getattr(reply_markup, "inline_keyboard", []):
            converted_row = []
            for button in row:
                callback_data = getattr(button, "callback_data", None)
                if callback_data is not None:
                    converted_row.append(TelethonButton.inline(
                        text=button.text,
                        data=str(callback_data).encode("utf-8"),
                        style=getattr(button, "style", None),
                    ))
                elif getattr(button, "url", None):
                    converted_row.append(TelethonButton.url(
                        button.text, button.url, style=getattr(button, "style", None)
                    ))
            if converted_row:
                telethon_buttons.append(converted_row)

    # Use Telegram's maximum supported 512 KB upload parts. This reduces the
    # number of upload requests for PDFs while keeping a single upload (no re-upload).
    document.seek(0)
    file_size = document.getbuffer().nbytes
    uploaded_file = await _mtproto_client.upload_file(
        document,
        file_name=file_name,
        file_size=file_size,
        part_size_kb=512,
        progress_callback=progress_callback,
    )
    return await _mtproto_client.send_file(
        entity=int(chat_id),
        file=uploaded_file,
        caption=caption,
        force_document=True,
        file_name=file_name,
        parse_mode="html",
        buttons=telethon_buttons,
    )


def build_single_pdf_navigation(uid, source, index, total):
    """Inline controls attached to a single-chapter PDF message."""
    code = source_code(source)
    rows = []
    nav = []
    if index > 0:
        nav.append(InlineKeyboardButton("⬅️ السابق", callback_data="pdfnav_prev_" + code + "_" + str(index - 1)))
    if index + 1 < total:
        nav.append(InlineKeyboardButton("التالي ➡️", callback_data="pdfnav_next_" + code + "_" + str(index + 1)))
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton("رجوع إلى غلاف المانجا 📚", callback_data="pdfnav_back_" + code)])
    return InlineKeyboardMarkup(rows)


def build_merged_pdf_navigation(source):
    code = source_code(source)
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔴 اختيار نطاق فصول جديد", callback_data="pdfmerge_range_" + code)],
        [InlineKeyboardButton("🔵 دمج 10 فصول تالية", callback_data="pdfmerge_next_" + code)],
        [InlineKeyboardButton("⬅️ رجوع إلى قائمة الفصول", callback_data="pdfnav_back_" + code)],
    ])


async def close_mtproto_uploader():
    global _mtproto_client
    if _mtproto_client is not None and _mtproto_client.is_connected():
        await _mtproto_client.disconnect()
    _mtproto_client = None

ADMINS = [OWNER_ID]; OWNER_IDS = [OWNER_ID]
MAX_WORKERS = 15
CHECK_INTERVAL = 15*60
BACKUP_INTERVAL = 24*3600

BACKUP_DIR="backups"; os.makedirs(BACKUP_DIR,exist_ok=True)
user_data={}; BOT_USERNAME=None; latest_manga_cache=[]
active_downloads = set(); active_downloads_lock = threading.Lock()
def try_lock_download(uid):
    with active_downloads_lock:
        if uid in active_downloads: return False
        active_downloads.add(uid); return True
def unlock_download(uid):
    with active_downloads_lock: active_downloads.discard(uid)
def is_downloading(uid):
    with active_downloads_lock: return uid in active_downloads

class FakeCallback:
    def __init__(self, user, message, data):
        self.from_user = user; self.message = message; self.data = data
        self.id = ""; self.chat_instance = ""
    async def answer(self, *args, **kwargs): return None

async def _reopen_admin_page(client, uid, msg, cb_data):
    fake = FakeCallback(type('U',(),{'id':uid,'username':None,'first_name':'','last_name':''})(), msg, cb_data)
    try: await unified_callback(client, fake)
    except Exception as e:  pass

# ============ SQLite ============
DB_PATH = "bot.db"
_local = threading.local()
_write_lock = threading.RLock()
_db_init_lock = threading.Lock()

def _conn():
    """اتصال SQLite مستقل لكل thread، دون تغيير journal_mode عند كل اتصال."""
    if not hasattr(_local, "conn"):
        c = sqlite3.connect(
            DB_PATH,
            check_same_thread=False,
            timeout=60,
            isolation_level="DEFERRED",
        )
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA busy_timeout=60000")
        c.execute("PRAGMA synchronous=NORMAL")
        _local.conn = c
    return _local.conn

def _enable_wal(c):
    """تفعيل WAL مرة واحدة عند تهيئة قاعدة البيانات."""
    for attempt in range(6):
        try:
            mode = c.execute("PRAGMA journal_mode").fetchone()[0]
            if str(mode).lower() != "wal":
                c.execute("PRAGMA journal_mode=WAL")
            return
        except sqlite3.OperationalError as e:
            if "locked" not in str(e).lower() or attempt == 5:
                raise
            time.sleep(0.25 * (attempt + 1))

def _execute(sql, params=()):
    """تنفيذ الكتابة بقفل موحد وإعادة محاولة تدريجية عند SQLITE_BUSY/LOCKED."""
    for attempt in range(6):
        try:
            with _write_lock:
                c = _conn()
                cur = c.execute(sql, params)
                c.commit()
                return cur
        except sqlite3.OperationalError as e:
            if "locked" not in str(e).lower() or attempt == 5:
                raise
            time.sleep(0.25 * (attempt + 1))

def _init_db():
    with _db_init_lock:
        c = _conn()
        _enable_wal(c)
    c.executescript("""
    CREATE TABLE IF NOT EXISTS users (uid INTEGER PRIMARY KEY, joined REAL NOT NULL, downloads INTEGER NOT NULL DEFAULT 0, points INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS user_languages (uid INTEGER PRIMARY KEY, language TEXT NOT NULL DEFAULT 'ar');
    CREATE TABLE IF NOT EXISTS favorites (uid INTEGER NOT NULL, identifier TEXT NOT NULL, source TEXT NOT NULL, title TEXT NOT NULL, manga_url TEXT NOT NULL, cover TEXT, last_chapter TEXT, notify INTEGER NOT NULL DEFAULT 1, PRIMARY KEY (uid, identifier, source));
    CREATE TABLE IF NOT EXISTS fav_settings (uid INTEGER PRIMARY KEY, notifications_enabled INTEGER NOT NULL DEFAULT 1);
    CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS daily_usage (uid INTEGER PRIMARY KEY, last_reset REAL NOT NULL, used INTEGER NOT NULL DEFAULT 0, bonus INTEGER NOT NULL DEFAULT 0, reset_expires REAL NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS referrals (owner_id INTEGER NOT NULL, referred_id INTEGER NOT NULL, ts REAL NOT NULL, rewarded INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (owner_id, referred_id));
    CREATE TABLE IF NOT EXISTS manga_share_links (code TEXT PRIMARY KEY, source TEXT NOT NULL, identifier TEXT NOT NULL, created_at REAL NOT NULL);
    CREATE TABLE IF NOT EXISTS bots (bid TEXT PRIMARY KEY, token TEXT NOT NULL, name TEXT NOT NULL, target_id INTEGER, added REAL NOT NULL, added_by INTEGER, last_sent REAL NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS admins (uid INTEGER PRIMARY KEY);
    CREATE TABLE IF NOT EXISTS banned (uid INTEGER PRIMARY KEY);
    CREATE TABLE IF NOT EXISTS download_stats (id INTEGER PRIMARY KEY CHECK (id = 1), total_downloads INTEGER NOT NULL DEFAULT 0);
    INSERT OR IGNORE INTO download_stats (id, total_downloads) VALUES (1, 0);
    """)
    user_cols = [r["name"] for r in c.execute("PRAGMA table_info(users)").fetchall()]
    if "points" not in user_cols: c.execute("ALTER TABLE users ADD COLUMN points INTEGER NOT NULL DEFAULT 0")
    cols = [r["name"] for r in c.execute("PRAGMA table_info(daily_usage)").fetchall()]
    if "merge_used" not in cols: c.execute("ALTER TABLE daily_usage ADD COLUMN merge_used INTEGER NOT NULL DEFAULT 0")
    if "merge_bonus" not in cols: c.execute("ALTER TABLE daily_usage ADD COLUMN merge_bonus INTEGER NOT NULL DEFAULT 0")
    if "single_reset_at" not in cols: c.execute("ALTER TABLE daily_usage ADD COLUMN single_reset_at REAL NOT NULL DEFAULT 0")
    if "merge_reset_at" not in cols: c.execute("ALTER TABLE daily_usage ADD COLUMN merge_reset_at REAL NOT NULL DEFAULT 0")
    c.execute("""CREATE TABLE IF NOT EXISTS gift_links (
        code TEXT PRIMARY KEY, single_amount INTEGER NOT NULL, merge_amount INTEGER NOT NULL,
        max_users INTEGER NOT NULL, used_count INTEGER NOT NULL DEFAULT 0,
        created_by INTEGER NOT NULL, created_at REAL NOT NULL, expires_at REAL NOT NULL,
        active INTEGER NOT NULL DEFAULT 1)""")
    c.execute("""CREATE TABLE IF NOT EXISTS gift_claims (
        code TEXT NOT NULL, uid INTEGER NOT NULL, claimed_at REAL NOT NULL,
        PRIMARY KEY (code, uid))""")
    # Complaints are delivered directly to the owner and are never stored.
    c.execute("DROP TABLE IF EXISTS complaints")
    c.execute("DROP TABLE IF EXISTS vip_users")
    c.commit()
    gift_cols = [r["name"] for r in c.execute("PRAGMA table_info(gift_links)").fetchall()]
    for col, ddl in [("allowed_users","TEXT DEFAULT NULL"),("channel_id","TEXT DEFAULT NULL"),
                     ("channel_message_id","INTEGER DEFAULT NULL"),("post_enabled","INTEGER DEFAULT 0"),
                     ("post_interval_hours","INTEGER DEFAULT 2"),("next_post_at","REAL DEFAULT 0"),
                     ("delete_scheduled_at","REAL DEFAULT 0"),("post_mode","TEXT DEFAULT 'auto'")]:
        if col not in gift_cols: c.execute(f"ALTER TABLE gift_links ADD COLUMN {col} {ddl}")
    c.commit()
_init_db()

REQUIRED_TABLES = {'users','settings','favorites','daily_usage','referrals','bots','admins','banned','download_stats','fav_settings','gift_links','gift_claims'}
def _validate_db_file(path):
    if not os.path.exists(path): return False, "الملف غير موجود"
    if os.path.getsize(path) < 4096: return False, "الملف تالف"
    try:
        c = sqlite3.connect(path)
        try: tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        finally: c.close()
        missing = REQUIRED_TABLES - tables
        if missing: return False, f"ناقصة: {', '.join(sorted(missing))}"
        return True, None
    except Exception as e: return False, f"تالف: {e}"

# ============ Settings ============
DEFAULTS = {
    "welcome_message":"✦ MANGA VIRUS ✦\n\nأهلاً بك في عالم المانجا والمانهوا.\nاكتشف أعمالك المفضلة، تابع أحدث الفصول، وحمّل قراءتك بصيغة PDF.",
    "bdf_image":None,"welcome_image":None,"favorites_image":None,"results_image":None,"sources_image":None,
    "force_sub_channels":[],"force_sub_message":"⚠️ يجب الاشتراك في القنوات أولاً\n\nاشترك ثم اضغط تحقق ✅",
    "force_sub_image":None,"force_sub_buttons":{},
    "daily_reward_amount":100,"daily_reward_interval":86400,"merge_daily_limit":50,"merge_max_per_file":10,
    "single_caption":"[ Ch {chapter} ] {title}\n@{bot_username}",
    "allow_parallel_downloads":False,
    "referral_bonus_single":50,"referral_bonus_merge":20,"maintenance_mode": False,
    "button_colors":{"success":"success","danger":"danger","primary":"primary"},
    "app_message_link":None,"tutorial_video_url":None,"custom_post_buttons":[],
}
def load_settings():
    s = dict(DEFAULTS)
    for row in _conn().execute("SELECT key, value FROM settings").fetchall():
        try: s[row["key"]] = json.loads(row["value"])
        except: pass
    return s
def save_settings():
    with _write_lock:
        c = _conn()
        for k, v in settings.items():
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (k, json.dumps(v, ensure_ascii=False)))
        c.commit()
settings = load_settings()
settings.pop("vip_contact_second", None)
for k, v in DEFAULTS.items():
    if k not in settings: settings[k] = v
# Migrate the former built-in caption once, while preserving custom admin captions.
if settings.get("single_caption") == "[ Ch {chapter} ] {title}\n@T7T0K_bot":
    settings["single_caption"] = DEFAULTS["single_caption"]
save_settings()
# Restore the previously discovered button catalog after a bot restart.
BUTTON_CATALOG.update(settings.get("button_catalog", {}))
NEW_SINGLE_CAPTION = DEFAULTS["single_caption"]

# ============ Users ============
def add_user(uid):
    try: u = int(uid)
    except: return False
    with _write_lock:
        c = _conn()
        if c.execute("SELECT 1 FROM users WHERE uid=?", (u,)).fetchone(): return False
        c.execute("INSERT INTO users (uid, joined, downloads) VALUES (?,?,0)", (u, time.time())); c.commit(); return True
def get_user_language(uid):
    row = _conn().execute("SELECT language FROM user_languages WHERE uid=?", (int(uid),)).fetchone()
    return str(row["language"]) if row and row["language"] in ("ar", "en") else None
def translate_ui_text(uid, value):
    """Translate common user-facing bot text for users who selected English."""
    if get_user_language(uid) != "en" or not isinstance(value, str):
        return value
    translations = {
        "❌ إغلاق": "❌ Close",
        "❌ إغلاق القائمة": "❌ Close menu",
        "❌ إغلاق اللوحة": "❌ Close panel",
        "🔙 رجوع": "🔙 Back",
        "⬅️ المصادر": "⬅️ Sources",
        "🏠 القائمة الرئيسية": "🏠 Main menu",
        "📞 تواصل": "📞 Contact",
        "🔗 مشاركة": "🔗 Share",
        "🔍 بحث جديد": "🔍 New search",
        "❌ حدث خطأ أثناء تشغيل البوت. تم تسجيل الخطأ، حاول مرة أخرى بعد قليل.": "❌ An error occurred while starting the bot. The error was logged. Please try again shortly.",
        "🔄 جاري فحص الفصول الجديدة...": "🔄 Checking for new chapters...",
        "✅ انتهى فحص المفضلات.": "✅ Favorites check completed.",
        "⛔ هذا الأمر للأدمن فقط.": "⛔ This command is for admins only.",
        "⛔ غير مصرح": "⛔ Unauthorized.",
        "⚠️ صيانة": "⚠️ Maintenance",
        "📩 شكوى": "📩 Complaint",
        "✍️ اكتب:": "✍️ Please type:",
        "⭐ المفضلات": "⭐ Favorites",
        "⚙️": "⚙️ Settings",
        "🔥 أحدث الفصول في المصدر المحدد:": "🔥 Latest chapters from the selected source:",
        "📚 اختر مصدر أحدث الفصول:": "📚 Choose a source for the latest chapters:",
        "❌ لا توجد مصادر متاحة حالياً.": "❌ No sources are currently available.",
        "❌ تعذر الاتصال حالياً:": "❌ Could not connect right now:",
        "🔍 اكتب اسم المانجا بعد الأمر، مثال:": "🔍 Enter a manga title after the command. Example:",
        "❌ ملغى": "❌ Cancelled.",
        "ℹ️ لا شيء قيد التنفيذ": "ℹ️ Nothing is currently in progress.",
        "رابط المانجا غير متوفر": "Manga link is unavailable.",
        "🔗 الرابط جاهز — انسخه": "🔗 Link is ready — copy it.",
        "⚠️ لا توجد بيانات، افتح المانجا أولاً": "⚠️ No data found. Open a manga first.",
        "⚠️ مصدر المانجا غير متاح": "⚠️ Manga source is unavailable.",
        "❌ لا رصيد": "❌ Insufficient balance.",
        "❌ لا يوجد رصيد": "❌ You have no remaining credits.",
        "❌ فشل التحميل": "❌ Download failed.",
        "⚠️ موجود": "⚠️ Already exists.",
        "لا فصول": "No chapters available.",
        "❌ لا نتائج أو المصدر غير متاح": "❌ No results or the source is unavailable.",
        "نتيجة": "results",
        "فصل": "chapter",
        "حد أقصى": "maximum",
        "💳 رصيد:": "💳 Balance:",
        "📝 أرسل: البداية-النهاية": "📝 Send: start-end",
        "مثال:": "Example:",
        "📚": "📚",
        "🎉 مبروك!": "🎉 Congratulations!",
        "حصلت على:": "You received:",
        "👤 عضو جديد": "👤 New member",
        "⚠️ حدث خطأ أثناء تشغيل البوت. تم تسجيل الخطأ، حاول مرة أخرى بعد قليل.": "⚠️ An error occurred while starting the bot. The error was logged. Please try again shortly.",
        "⚠️ رابط تطبيق البوت غير مضبوط حالياً.": "⚠️ The bot app link is not configured yet.",
        "❌ لا توجد فصول": "❌ No chapters available.",
        "❌ لا توجد نتائج": "❌ No results found.",
        "🔍 اختر المصدر للبحث عن:": "🔍 Choose a source to search for:",
        "🔍 اكتب اسم المانجا": "🔍 Enter a manga title",
        "⭐": "⭐",
        "🔔": "🔔",
        "🔕": "🔕",

        "⚠️ رابط تطبيق البوت غير مضبوط حالياً.": "⚠️ The bot app link is not configured yet.",
        "⚠️ اشترك أولاً": "⚠️ Please subscribe first.",
        "❌ إغلاق": "❌ Close",
        "🔙 رجوع": "🔙 Back",
        "📞 تواصل": "📞 Contact",
        "🔗 مشاركة": "🔗 Share",
        "🔍 بحث جديد": "🔍 New search",
        "⭐ المفضلات": "⭐ Favorites",
        "⚙️ إدارة": "⚙️ Manage",
        "❌ لا نتائج أو المصدر غير متاح": "❌ No results or the source is unavailable.",
        "❌ لا نتائج أو المصدر غير متاح\n": "❌ No results or the source is unavailable.\n",
        "لا فصول": "No chapters",
        "📚 فصل": "📚 chapters",
        "فصل": "chapter",
        "نتيجة": "results",
        "📖 فصل": "📖 Chapter",
        "📖 فصول": "📖 Chapters",
        "❌ لا رصيد": "❌ No credits",
        "⚠️ موجود": "⚠️ Already exists",
        "🔗 الرابط جاهز — انسخه": "🔗 Link is ready — copy it.",
        "📖 أحدث الفصول": "📖 Latest chapters",
        "📚 اختر مصدر أحدث الفصول:": "📚 Choose a source for the latest chapters:",
        "🔥 أحدث الفصول في المصدر المحدد:": "🔥 Latest chapters from the selected source:",
        "🔎 اكتب اسم المانجا": "🔎 Enter a manga title",
        "📩 تقديم شكوى": "📩 Submit a complaint",
        "👤 حسابي": "👤 My Account",
        "🔥 أحدث المانجا": "🔥 Latest Manga",
        "❓ مساعدة": "❓ Help",
        "⭐ مفضلاتي": "⭐ My Favorites",
        "🏷️ التصنيفات": "🏷️ Categories",
        "🔄 جاري فحص الفصول الجديدة...": "🔄 Checking for new chapters...",
        "✅ انتهى فحص المفضلات.": "✅ Favorites check completed.",
        "⚠️ البوت في وضع الصيانة": "⚠️ The bot is under maintenance.",
        "يرجى المحاولة لاحقاً": "Please try again later.",
        "🚫 أنت محظور": "🚫 You are banned from using this bot.",
        "⏳ جاري تحميل معلومات المانجا...": "⏳ Loading manga details...",
        "⚠️ لا توجد بيانات، افتح المانجا أولاً": "⚠️ No data found. Open a manga first.",
        "⚠️ مصدر المانجا غير متاح": "⚠️ Manga source is unavailable.",
        "رابط المانجا غير متوفر": "Manga link is unavailable.",
        "❌ لا توجد فصول.": "❌ No chapters are available.",
        "❌ لا توجد فصول": "❌ No chapters are available.",
        "❌ فشل التحميل": "❌ Download failed.",
        "❌ لا يوجد رصيد": "❌ You have no remaining credits.",
        "🧩 دمج الفصول": "🧩 Merge chapters",
        "💳 رصيد:": "💳 Balance:",
        "حد أقصى": "Maximum",
        "📝 أرسل: البداية-النهاية": "📝 Send: start-end",
        "مثال:": "Example:",
        "❌ تعذر جلب معلومات المانجا.": "❌ Could not retrieve manga information.",
        "📌 آخر فصل:": "📌 Latest chapter:",
        "❌ لا توجد مانجا حديثة في هذا المصدر": "❌ No recent manga found in this source.",
        "❌ تعذر تحميل أحدث الفصول من هذا المصدر": "❌ Could not load the latest chapters from this source.",
        "❌ تعذر تحميل قائمة المصادر": "❌ Could not load the source list.",
        "❌ تعذر جلب المعلومات": "❌ Could not retrieve the information.",
        "🔄 تحديث": "🔄 Refresh",
        "🏠 القائمة الرئيسية": "🏠 Main menu",
        "⬅️ المصادر": "⬅️ Sources",
        "⬅️ السابق": "⬅️ Previous",
        "التالي ➡️": "Next ➡️",
        "⏮ أول فصل": "⏮ First chapter",
        "آخر فصل ⏭": "Last chapter ⏭",
        "⭐ إضافة للمفضلة": "⭐ Add to favorites",
        "🗑️ إزالة من المفضلة": "🗑️ Remove from favorites",
        "🔔 الإشعارات مفعلة": "🔔 Notifications enabled",
        "🔕 الإشعارات معطلة": "🔕 Notifications disabled",
        "🔗 مشاركة المانجا": "🔗 Share manga",
        "✍️ اكتب:": "✍️ Type your message:",
        "تم الإرسال": "Sent successfully",
        "مفعلة": "Enabled",
        "معطلة": "Disabled",
        "⏳": "⏳",

        "🎉 مبروك! حصلت على هدية": "🎉 Congratulations! You received a gift",
        "📖 فصول مفردة:": "📖 Single chapters:",
        "🧩 فصول مدمجة:": "🧩 Merged chapters:",
        "❌ رابط غير موجود أو محذوف": "❌ This gift link does not exist or has been deleted.",
        "🔒 مخصص لمستخدمين معينين": "🔒 This gift is restricted to specific users.",
        "⏰ انتهت مدة الرابط، اسف": "⏰ Sorry, this gift link has expired.",
        "⚠️ وصل للحد الأقصى، اسف": "⚠️ Sorry, this gift link has reached its maximum number of uses.",
        "ℹ️ استلمت من هذا الرابط مسبقاً": "ℹ️ You have already claimed this gift.",
        "📖 فصل جديد": "📖 New chapter",
        "📖 فصل": "📖 Chapter",
        "🔔 دخل شخص عبر رابط الهدية": "🔔 Someone joined through your gift link",
        "📊": "📊",
        "📢 بدأ إرسال الإعلان": "📢 Announcement sent",

        "⚠️ البوت في وضع الصيانة": "⚠️ The bot is under maintenance.",
        "يرجى المحاولة لاحقاً": "Please try again later.",
        "🚫 أنت محظور": "🚫 You are banned from using this bot.",
        "🎁 تم تجديد رصيدك!": "🎁 Your balance has been renewed!",
        "📖 فصول مفردة:": "📖 Single chapters:",
        "🧩 فصول مدمجة:": "🧩 Merged chapters:",
        "📢 اشترك في": "📢 Join",
        "📞 تواصل": "📞 Contact",
        "📩 تقديم شكوى": "📩 Submit a complaint",
        "🔘": "🔘",
        "📖 رصيد الفصول": "📖 Chapter balance",
        "💰": "💰",
        "⏰": "⏰",
        "❌ لا رصيد": "❌ No credits",
        "❌ لا توجد نتائج أو المصدر غير متاح": "❌ No results or the source is unavailable.",
        "❌ لا توجد فصول": "❌ No chapters are available.",
        "⚠️": "⚠️",
        "تم التحقق!": "Verified!",
        "❌ لا فصول": "❌ No chapters are available.",

        "⚠️ نص الشكوى قصير جداً": "⚠️ Your complaint is too short.",
        "اكتب تفاصيل أكثر (3 أحرف على الأقل) حتى نتمكن من فهم المشكلة.": "Please provide more details (at least 3 characters) so we can understand the issue.",
        "🔢 صيغة نطاق الفصول غير صحيحة.": "🔢 Invalid chapter range format.",
        "أرسل رقم البداية ثم شرطة ثم رقم النهاية، مثال: 1-10.": "Send the starting chapter, a hyphen, then the ending chapter. Example: 1-10.",
        "📚 لم يتم العثور على فصول ضمن هذا النطاق.": "📚 No chapters were found in this range.",
        "تحقق من أرقام الفصول وأرسل نطاقاً آخر.": "Check the chapter numbers and send another range.",
        "📄 عدد الفصول يتجاوز الحد المسموح.": "📄 The chapter count exceeds the allowed limit.",
        "طلبت": "Requested",
        "فصلاً، والحد الأقصى لهذا الملف": "chapters; the maximum allowed in this file is",
        "💳 رصيد الدمج غير كافٍ.": "💳 Not enough merge credits.",
        "❌ تعذّر بدء تحميل الفصل.": "❌ Could not start the chapter download.",
        "لم يتم خصم الرصيد؛ حاول مرة أخرى بعد قليل.": "No credits were deducted. Please try again shortly.",
        "🧩 استخراج الفصول": "🧩 Extracting chapters",
        "📚 المكتمل:": "📚 Completed:",
        "✅ الناجح:": "✅ Successful:",
        "🖼️ الصور المستخرجة:": "🖼️ Images extracted:",
        "❌ تعذر تحميل صور هذا الفصل حالياً.": "❌ Could not retrieve chapter images right now.",
        "🧩 جاري تجهيز ملف الفصول المدمجة...": "🧩 Preparing the merged chapter file...",
        "🧩 ملف مدمج": "🧩 Merged file",
        "📚 اختر مصدر أحدث الفصول:": "📚 Choose a source for the latest chapters:",
        "🔥 أحدث الفصول في المصدر المحدد:": "🔥 Latest chapters from the selected source:",
        "🏷️ التصنيفات": "🏷️ Categories",
        "❌ لا توجد فصول": "❌ No chapters are available.",
        "📖 فصل": "📖 chapters",
        "🔄 تحديث": "🔄 Refresh",
        "📤 يتم إرسال الملف إلى تيليجرام...": "📤 Sending the file to Telegram...",
        "⚡ نسبة الإنجاز:": "⚡ Progress:",
        "📦 الحجم المرسل:": "📦 Uploaded size:",
        "أسبوعي / شهري / سنوي": "Weekly / Monthly / Yearly",
        "✨ المميزات:": "✨ Benefits:",
        "├ ♾️ تحميل غير محدود": "├ ♾️ Unlimited downloads",
        "├ ⭐ المفضلة": "├ ⭐ Favorites",
        "├ 🧩 دمج غير محدود": "├ 🧩 Unlimited merges",
        "└ ⚡ أولوية في الدعم": "└ ⚡ Priority support",
        "💬 تواصل:": "💬 Contact:",
        "📅 الخطة:": "📅 Plan:",
        "⏳ يوم": "⏳ days",
        "📆": "📆",
        "📚": "📚",
        "🔎 اختر المصدر": "🔎 Choose a source",
        "❌ لا توجد نتائج": "❌ No results found",
        "🏠 القائمة الرئيسية": "🏠 Main menu",
        "🔙 رجوع": "🔙 Back",
        "⬅️ المصادر": "⬅️ Sources",
        "التالي ➡️": "Next ➡️",
        "⬅️ السابق": "⬅️ Previous",
        "⏮ أول فصل": "⏮ First chapter",
        "آخر فصل ⏭": "Last chapter ⏭",
        "⭐ إضافة للمفضلة": "⭐ Add to favorites",
        "🗑️ إزالة من المفضلة": "🗑️ Remove from favorites",
        "🔔 الإشعارات مفعلة": "🔔 Notifications enabled",
        "🔕 الإشعارات معطلة": "🔕 Notifications disabled",
        "🧩 دمج الفصول": "🧩 Merge chapters",
        "🔗 مشاركة المانجا": "🔗 Share manga",
        "⬅️ مصادر أحدث الفصول": "⬅️ Latest chapter sources",
        "❌ إغلاق": "❌ Close",
        "📩 شكوى": "📩 Complaint",
        "✍️ اكتب:": "✍️ Type your message:",
        "تم الإرسال": "Sent successfully",
        "❌ لا يوجد رصيد": "❌ You have no remaining credits.",
        "ادعُ صديقاً": "Invite a friend",
        "⏳ جاري تحميل الفصل": "⏳ Downloading chapter",
        "📥 جاري تحميل الفصل": "📥 Downloading chapter",
        "وتجهيز PDF...": "and preparing the PDF...",
        "📊 المتبقي:": "📊 Remaining:",
        "❌ فشل التحميل": "❌ Download failed.",

        "⚠️ أرسل اسم مانجا صحيحاً للبحث.": "⚠️ Please send a valid manga title to search.",
        "⚠️ نص الشكوى قصير جداً": "⚠️ Your complaint is too short.",
        "اكتب تفاصيل أكثر (3 أحرف على الأقل) حتى نتمكن من فهم المشكلة.": "Please provide more details (at least 3 characters) so we can understand the issue.",
        "🔢 صيغة نطاق الفصول غير صحيحة.": "🔢 Invalid chapter range format.",
        "أرسل رقم البداية ثم شرطة ثم رقم النهاية، مثال: 1-10.": "Send the starting chapter, a hyphen, then the ending chapter. Example: 1-10.",
        "📚 لم يتم العثور على فصول ضمن هذا النطاق.": "📚 No chapters were found in this range.",
        "تحقق من أرقام الفصول وأرسل نطاقاً آخر.": "Check the chapter numbers and send another range.",
        "📄 عدد الفصول يتجاوز الحد المسموح.": "📄 The chapter count exceeds the allowed limit.",
        "💳 رصيد الدمج غير كافٍ.": "💳 Not enough merge credits.",
        "المطلوب:": "Required:",
        "المتاح:": "Available:",
        "⏳ يوجد تحميل آخر قيد التنفيذ.": "⏳ Another download is already in progress.",
        "انتظر حتى يكتمل ثم حاول مجدداً.": "Please wait until it finishes, then try again.",
        "❌ تعذّر بدء تحميل الفصل.": "❌ Could not start the chapter download.",
        "لم يتم خصم الرصيد؛ حاول مرة أخرى بعد قليل.": "No credits were deducted. Please try again shortly.",
        "🧩 بدأ تجهيز ملف دمج الفصول": "🧩 Preparing the merged chapter file",
        "📚 النطاق:": "📚 Range:",
        "🔢 عدد الفصول:": "🔢 Number of chapters:",
        "⏳ يرجى الانتظار...": "⏳ Please wait...",
        "❌ تعذر تحميل صور هذا الفصل حالياً.": "❌ Could not retrieve this chapter’s images right now.",
        "❌ فشل تجهيز ملف دمج الفصول.": "❌ Failed to create the merged chapter file.",
        "تمت إعادة الرصيد إلى حسابك.": "Your credits have been refunded.",
        "🧩 ملف مدمج": "🧩 Merged file",
        "❌ لا يوجد رصيد": "❌ You have no remaining credits.",
        "ادعُ صديقاً 🔗": "Invite a friend 🔗",
        "⏳ جاري تحميل الفصل": "⏳ Downloading chapter",
        "📥 جاري تحميل الفصل": "📥 Downloading chapter",
        "وتجهيز PDF...": "and preparing the PDF...",
        "📊 المتبقي:": "📊 Remaining:",
        "❌ فشل التحميل": "❌ Download failed.",
        "اختر:": "Choose:",
        "📚 اختر مصدر أحدث الفصول:": "📚 Choose a source for the latest chapters:",
        "🔥 أحدث الفصول في المصدر المحدد:": "🔥 Latest chapters from the selected source:",
        "⏳ جاري تحميل معلومات المانجا...": "⏳ Loading manga details...",
        "رابط المانجا غير متوفر": "Manga link is unavailable.",
        "❌ تعذر جلب المعلومات": "❌ Could not retrieve manga information.",
        "❌ لا توجد فصول": "❌ No chapters are available.",
        "📌 آخر فصل:": "📌 Latest chapter:",
        "🔗 رابط مشاركة المانجا": "🔗 Manga sharing link",
        "💡 انسخ الرابط وشاركه مع أصدقائك": "💡 Copy the link and share it with your friends.",
        "✨ عند فتحه يفتح البوت ويعرض المانجا تلقائياً": "✨ Opening it will launch the bot and display the manga automatically.",
        "✨ تحميل غير محدود": "✨ Unlimited downloads",
        "⏰ تجديد:": "⏰ Resets in:",
        "⚡ تصفير:": "⚡ Reset in:",
        "🔗 مشاركة البوت": "🔗 Share the bot",
        "احصل على مكافآت لكل صديق:": "Earn rewards for every friend:",
        "رابطك:": "Your link:",
        "🎁 جرب هذا البوت!": "🎁 Try this bot!",
        "👤 تواصل مع الأدمن": "👤 Contact the admin",
        "👥 تواصل بديل": "👥 Alternative contact",
        "💡 يمكنك الترقية": "💡 You can upgrade.",
        "⏰ الوقت": "⏰ Timers",
        "⏱️ مدة التجديد:": "⏱️ Reset interval:",
        "📅 مسجل:": "📅 Joined:",
        "⬇️ التحميلات:": "⬇️ Downloads:",
        "🆔 المعرّف:": "🆔 ID:",
        "📝 اليوزر:": "📝 Username:",
        "❌ تعذر فتح المانجا:": "❌ Could not open manga:",
        "⚠️ هذا المصدر لم يعد متاحاً.": "⚠️ This source is no longer available.",
        "❌ تعذر جلب معلومات المانجا.": "❌ Could not retrieve manga information.",
        "⚠️ رابط المانجا غير موجود": "⚠️ Manga link not found.",
        "⚠️ لا توجد بيانات، افتح المانجا أولاً": "⚠️ No manga data. Open a manga first.",
        "⚠️ مصدر المانجا غير متاح": "⚠️ Manga source is unavailable.",
        "🔗 الرابط جاهز — انسخه": "🔗 Link is ready — copy it.",
        "⚠️ اشترك أولاً": "⚠️ Please subscribe first.",
        "⚠️ اشترك في جميع القنوات أولاً": "⚠️ Please join all required channels first.",
        "🔍 بحث جديد": "🔍 New search",
        "❌ لا نتائج أو المصدر غير متاح": "❌ No results or the source is unavailable.",
        "مفعلة": "Enabled",
        "معطلة": "Disabled",
        "الإشعارات مفعلة": "Notifications enabled",
        "الإشعارات معطلة": "Notifications disabled",

        "🔎 أرسل اسم المانجا أو المانهوا التي تريد البحث عنها.": "🔎 Send the name of the manga or manhwa you want to search for.",
        "مثال: Solo Leveling": "Example: Solo Leveling",
        "للإلغاء أرسل /cancel": "To cancel, send /cancel",
        "🔍 اختر المصدر للبحث عن:": "🔍 Choose a source to search:",
        "🔍 اكتب اسم المانجا بعد الأمر، مثال:": "🔍 Enter the manga name after the command. Example:",
        "❌ لا توجد مصادر متاحة حالياً.": "❌ No sources are currently enabled.",
        "❌ تعذر الاتصال حالياً:": "❌ Could not connect right now:",
        "❌ إغلاق": "❌ Close",
        "❌ إلغاء": "❌ Cancel",
        "❌ ملغى": "❌ Cancelled",
        "ℹ️ لا شيء قيد التنفيذ": "ℹ️ Nothing is currently in progress.",
        "📩 شكوى": "📩 Complaint",
        "✍️ اكتب:": "✍️ Please type your message:",
        "❓ مساعدة": "❓ Help",
        "🔍 /search الاسم": "🔍 /search name",
        "📚 4 مصادر": "📚 4 sources",
        "📖 فردي:": "📖 Single downloads:",
        "🧩 دمج:": "🧩 Chapter merges:",
        "📎 حد الملف:": "📎 File limit:",
        "🔗 إحالة: فردي": "🔗 Referral: single",
        " / دمج": " / merge",
        "⚠️ هذا المصدر لم يعد متاحاً.": "⚠️ This source is no longer available.",
        "❌ تعذر جلب معلومات المانجا.": "❌ Could not retrieve manga information.",
        "❌ لا توجد فصول.": "❌ No chapters are available.",
        "📖 فصل": "📖 chapters",
        "📌 آخر فصل:": "📌 Latest chapter:",
        "📚 اختر مصدر أحدث الفصول:": "📚 Choose a source for the latest chapters:",
        "🔥 أحدث الفصول في المصدر المحدد:": "🔥 Latest chapters from the selected source:",
        "❌ تعذر تحميل قائمة المصادر": "❌ Could not load the source list.",
        "❌ لا توجد مانجا حديثة في هذا المصدر": "❌ No recent manga found in this source.",
        "⬅️ المصادر": "⬅️ Sources",
        "🏠 القائمة الرئيسية": "🏠 Main menu",
        "🏷️ التصنيفات": "🏷️ Categories",
        "❌ تعذر تحميل أحدث الفصول من هذا المصدر": "❌ Could not load the latest chapters from this source.",
        "⏳ جاري تحميل معلومات المانجا...": "⏳ Loading manga details...",
        "رابط المانجا غير متوفر": "Manga link is unavailable.",
        "❌ تعذر جلب المعلومات": "❌ Could not retrieve the information.",
        "❌ لا توجد فصول": "❌ No chapters are available.",
        "⚠️ رابط المانجا غير موجود": "⚠️ Manga link not found.",
        "🔄": "🔄",
        "⭐ المفضلات": "⭐ Favorites",
        "⚙️": "⚙️",
        "اختر:": "Choose:",
        "مفعلة": "Enabled",
        "معطلة": "Disabled",
        "🔔 الإشعارات مفعلة": "🔔 Notifications enabled",
        "🔕 الإشعارات معطلة": "🔕 Notifications disabled",
        "👤 حسابي": "👤 My Account",
        "👤 عضو عادي": "👤 Standard member",
        "📊 رصيدي": "📊 My balance",
        "📊 رصيد الفصول": "📊 Chapter balance",
        "🔗 مشاركة البوت": "🔗 Share the bot",
        "احصل على مكافآت لكل صديق:": "Earn rewards for every friend:",
        "رابطك:": "Your link:",
        "📤 مشاركة": "📤 Share",
        "✨ المميزات:": "✨ Benefits:",
        "├ ♾️ تحميل غير محدود": "├ ♾️ Unlimited downloads",
        "├ ⭐ المفضلة": "├ ⭐ Favorites",
        "├ 🧩 دمج غير محدود": "├ 🧩 Unlimited merges",
        "└ ⚡ أولوية في الدعم": "└ ⚡ Priority support",
        "💬 تواصل:": "💬 Contact:",
        "💡 يمكنك الترقية": "💡 You can upgrade.",
        "⏰ الوقت": "⏰ Timers",
        "✅ جاهز": "✅ Ready",
        "📅 مسجل:": "📅 Joined:",
        "⬇️ التحميلات:": "⬇️ Downloads:",
        "🆔 المعرّف:": "🆔 ID:",
        "📝 اليوزر:": "📝 Username:",
        "📖 فردي": "📖 Single downloads",
        "🧩 دمج": "🧩 Merges",
        "📚": "📚",
        "📊 رصيد الفصول": "📊 Chapter balance",
        "📊 رصيدي": "📊 My balance",
        "📖 فردي": "📖 Single downloads",
        "🧩 دمج": "🧩 Merges",
        "👤 عضو عادي": "👤 Standard member",
        "📅 الخطة:": "📅 Plan:",
        "📅 أسبوع": "📅 Week",
        "📆 شهر": "📆 Month",
        "🗓️ سنة": "🗓️ Year",
        "⏳ المدة المتبقية:": "⏳ Time remaining:",
        "⏰ تجديد:": "⏰ Resets in:",
        "⚡ تصفير:": "⚡ Reset in:",
        "🔗 مشاركة البوت": "🔗 Share the bot",
        "احصل على مكافآت لكل صديق:": "Earn rewards for every friend:",
        "رابطك:": "Your link:",
        "💡 يمكنك الترقية": "💡 You can upgrade.",
        "⏰ الوقت": "⏰ Timers",
        "⏱️ مدة التجديد:": "⏱️ Reset interval:",
        "📅 مسجل:": "📅 Joined:",
        "⬇️ التحميلات:": "⬇️ Downloads:",
        "🆔 المعرّف:": "🆔 User ID:",
        "📝 اليوزر:": "📝 Username:",
        "⚠️ أرسل اسم مانجا صحيحاً للبحث.": "⚠️ Please send a valid manga title to search.",
        "⚠️ نص الشكوى قصير جداً": "⚠️ Your complaint is too short.",
        "اكتب تفاصيل أكثر (3 أحرف على الأقل) حتى نتمكن من فهم المشكلة.": "Please provide more details (at least 3 characters) so we can understand the issue.",
        "🔢 صيغة نطاق الفصول غير صحيحة.": "🔢 Invalid chapter range format.",
        "أرسل رقم البداية ثم شرطة ثم رقم النهاية، مثال: 1-10.": "Send the starting chapter, a hyphen, then the ending chapter. Example: 1-10.",
        "📚 لم يتم العثور على فصول ضمن هذا النطاق.": "📚 No chapters were found in this range.",
        "تحقق من أرقام الفصول وأرسل نطاقاً آخر.": "Check the chapter numbers and send another range.",
        "📄 عدد الفصول يتجاوز الحد المسموح.": "📄 The chapter count exceeds the allowed limit.",
        "طلبت": "Requested",
        "فصلاً، والحد الأقصى لهذا الملف": "chapters; the maximum allowed in this file is",
        "💳 رصيد الدمج غير كافٍ.": "💳 Not enough merge credits.",
        "المطلوب:": "Required:",
        "المتاح:": "Available:",
        "⏳ يوجد تحميل آخر قيد التنفيذ.": "⏳ Another download is already in progress.",
        "انتظر حتى يكتمل ثم حاول مجدداً.": "Please wait until it finishes, then try again.",
        "❌ تعذّر بدء تحميل الفصل.": "❌ Could not start the chapter download.",
        "لم يتم خصم الرصيد؛ حاول مرة أخرى بعد قليل.": "No credits were deducted. Please try again shortly.",
        "🧩 بدأ تجهيز ملف دمج الفصول": "🧩 Preparing the merged chapter file",
        "📚 النطاق:": "📚 Range:",
        "🔢 عدد الفصول:": "🔢 Number of chapters:",
        "⏳ يرجى الانتظار...": "⏳ Please wait...",
        "🧩 استخراج الفصول": "🧩 Extracting chapters",
        "📚 المكتمل:": "📚 Completed:",
        "✅ الناجح:": "✅ Successful:",
        "🖼️ الصور المستخرجة:": "🖼️ Images extracted:",
        "❌ تعذر تحميل صور هذا الفصل حالياً.": "❌ Could not retrieve chapter images right now.",
        "🧩 جاري تجهيز ملف الفصول المدمجة...": "🧩 Preparing the merged chapter file...",
        "❌ فشل تجهيز ملف دمج الفصول.": "❌ Failed to create the merged chapter file.",
        "تمت إعادة الرصيد إلى حسابك.": "Your credits have been refunded.",
        "📤 يتم إرسال الملف إلى تيليجرام...": "📤 Sending the file to Telegram...",
        "⚡ نسبة الإنجاز:": "⚡ Progress:",
        "📦 الحجم المرسل:": "📦 Uploaded size:",
        "❌ تعذّر رفع ملف PDF إلى تيليجرام.": "❌ Could not upload the PDF to Telegram.",
        "تم إرجاع رصيد الدمج إلى حسابك؛ حاول مرة أخرى لاحقاً.": "Your merge credits have been refunded. Please try again later.",
        "🧩 ملف مدمج": "🧩 Merged file",
        "📖 فصول مفردة:": "📖 Single chapters:",
        "🧩 فصول مدمجة:": "🧩 Merged chapters:",
        "🎉 مبروك!": "🎉 Congratulations!",
        "حصلت على:": "You received:",
        "🎁 تم تجديد رصيدك!": "🎁 Your balance has been renewed!",
        "📖 فصل جديد": "📖 New chapter",
        "🔔 دخل شخص عبر رابط الهدية": "🔔 Someone joined through your gift link",
        "⏰ انتهت مدة الرابط، اسف": "⏰ Sorry, this gift link has expired.",
        "⚠️ وصل للحد الأقصى، اسف": "⚠️ Sorry, this gift link has reached its maximum number of uses.",
        "ℹ️ استلمت من هذا الرابط مسبقاً": "ℹ️ You have already claimed this gift.",
        "❌ رابط غير موجود أو محذوف": "❌ This gift link does not exist or has been deleted.",
        "🔒 مخصص لمستخدمين معينين": "🔒 This gift is restricted to specific users.",
        "📢 اشترك في": "📢 Join",
        "⚠️ اشترك في جميع القنوات أولاً": "⚠️ Please join all required channels first.",
        "تم التحقق!": "Verified!",
        "🔍 اختر المصدر للبحث عن:": "🔍 Choose a source to search:",
        "❌ لا توجد مصادر متاحة حالياً.": "❌ No sources are currently available.",
        "❌ تعذر الاتصال حالياً:": "❌ Could not connect right now:",
        "❌ لا نتائج أو المصدر غير متاح": "❌ No results or the source is unavailable.",
        "❌ لا توجد فصول.": "❌ No chapters are available.",
        "❌ تعذر جلب معلومات المانجا.": "❌ Could not retrieve manga information.",
        "❌ تعذر تحميل أحدث الفصول من هذا المصدر": "❌ Could not load the latest chapters from this source.",
        "❌ لا توجد مانجا حديثة في هذا المصدر": "❌ No recent manga found in this source.",
        "🔔 الإشعارات مفعلة": "🔔 Notifications enabled",
        "🔕 الإشعارات معطلة": "🔕 Notifications disabled",
        "⭐ إضافة للمفضلة": "⭐ Add to favorites",
        "🗑️ إزالة من المفضلة": "🗑️ Remove from favorites",
        "🔗 مشاركة المانجا": "🔗 Share manga",
        "التالي ➡️": "Next ➡️",
        "⬅️ السابق": "⬅️ Previous",
        "⏮ أول فصل": "⏮ First chapter",
        "آخر فصل ⏭": "Last chapter ⏭",
        "🔙 رجوع": "🔙 Back",
        "❌ إغلاق": "❌ Close",
        "❌ إلغاء": "❌ Cancel",
        "🔍 بحث جديد": "🔍 New search",
        "🏠 القائمة الرئيسية": "🏠 Main menu",
        "🏷️ التصنيفات": "🏷️ Categories",
        "🔥 أحدث المانجا": "🔥 Latest Manga",
        "👤 حسابي": "👤 My Account",
        "❓ مساعدة": "❓ Help",
        "⭐ مفضلاتي": "⭐ My Favorites",
    }
    result = value
    for ar, en in sorted(translations.items(), key=lambda item: len(item[0]), reverse=True):
        result = result.replace(ar, en)
    return result

def set_user_language(uid, language):
    language = "en" if str(language).lower() == "en" else "ar"
    _execute("INSERT OR REPLACE INTO user_languages (uid, language) VALUES (?,?)", (int(uid), language))
    return language
def language_keyboard():
    return InlineKeyboardMarkup([[InlineKeyboardButton("🇬🇧 English", callback_data="language_en"), InlineKeyboardButton("🇮🇶 العربية", callback_data="language_ar")]])
def language_prompt_text():
    return "✦ MANGA VIRUS ✦\n\n🌐 اختر لغة تجربتك / Choose your language"
def get_users_count(): return _conn().execute("SELECT COUNT(*) FROM users").fetchone()[0]
def get_all_user_ids(): return [r["uid"] for r in _conn().execute("SELECT uid FROM users").fetchall()]
def get_user_downloads(uid):
    try: u = int(uid)
    except: return 0
    row = _conn().execute("SELECT downloads FROM users WHERE uid=?", (u,)).fetchone()
    return row["downloads"] if row else 0
def get_user_joined(uid):
    try: u = int(uid)
    except: return time.time()
    row = _conn().execute("SELECT joined FROM users WHERE uid=?", (u,)).fetchone()
    return row["joined"] if row else time.time()
def increment_user_downloads(uid, amount=1):
    try:
        u = int(uid)
        amount = max(1, int(amount))
    except: return
    _execute(
        """INSERT INTO users (uid, joined, downloads) VALUES (?,?,?)
           ON CONFLICT(uid) DO UPDATE SET downloads = downloads + excluded.downloads""",
        (u, time.time(), amount),
    )
def increment_download_count(uid=None, chapter_count=1):
    _execute("UPDATE download_stats SET total_downloads = total_downloads + 1 WHERE id = 1")
    if uid is not None:
        increment_user_downloads(uid, chapter_count)
        _execute("UPDATE users SET points = points + 1 WHERE uid=?", (int(uid),))
def get_download_count():
    row = _conn().execute("SELECT total_downloads FROM download_stats WHERE id=1").fetchone()
    return row["total_downloads"] if row else 0

def get_top_download_users(limit=10):
    return _conn().execute(
        "SELECT uid, downloads AS score FROM users WHERE downloads > 0 ORDER BY downloads DESC, joined ASC LIMIT ?",
        (int(limit),),
    ).fetchall()

def get_top_referrers(limit=10):
    return _conn().execute(
        "SELECT owner_id AS uid, COUNT(*) AS score FROM referrals WHERE rewarded=1 GROUP BY owner_id ORDER BY score DESC, owner_id ASC LIMIT ?",
        (int(limit),),
    ).fetchall()

def get_top_point_users(limit=10):
    return _conn().execute(
        "SELECT uid, points AS score FROM users WHERE points > 0 ORDER BY points DESC, joined ASC LIMIT ?",
        (int(limit),),
    ).fetchall()

def build_top_keyboard(uid):
    en = get_user_language(uid) == "en"
    rows = [
        [InlineKeyboardButton("📥 Top Downloads" if en else "📥 توب تحميل", callback_data="top_downloads")],
        [InlineKeyboardButton("👥 Top Participants" if en else "👥 توب مشاركين", callback_data="top_participants")],
        [InlineKeyboardButton("⭐ Top Points" if en else "⭐ توب أكثر نقاط", callback_data="top_points")],
        [InlineKeyboardButton("⬅️ Back" if en else "⬅️ رجوع", callback_data="top_menu_back")],
    ]
    return InlineKeyboardMarkup(rows)

def build_top_text(uid, kind):
    en = get_user_language(uid) == "en"
    configs = {
        "top_downloads": (
            get_top_download_users(),
            "📥 توب تحميلات الفصول" if not en else "📥 Top Chapter Downloads",
            "يعرض أكثر الأعضاء تحميلاً للفصول. كل فصل داخل ملف الدمج يُحسب بشكل مستقل." if not en else "Ranks members by chapters downloaded. Each chapter in a merged PDF counts separately.",
            "فصل" if not en else "chapters",
        ),
        "top_participants": (
            get_top_referrers(),
            "👥 توب المشاركين عبر رابط الدعوة" if not en else "👥 Top Invite Participants",
            "يعرض أكثر الأعضاء الذين جلبوا مشاركين جدد عبر رابط الدعوة بعد إكمالهم الاشتراك." if not en else "Ranks members who invited the most new users through their invite link after they complete subscription.",
            "مشارك" if not en else "participants",
        ),
        "top_points": (
            get_top_point_users(),
            "⭐ توب أكثر نقاط" if not en else "⭐ Top Points",
            "كل تحميل ناجح = نقطة واحدة، وكل دعوة مكتملة الاشتراك = 10 نقاط." if not en else "Each successful PDF download earns 1 point; each invited user who completes subscription earns 10 points.",
            "نقطة" if not en else "points",
        ),
    }
    rows, heading, description, unit = configs[kind]
    lines = [heading, "", description, ""]
    if not rows:
        lines.append("لا توجد نتائج حتى الآن." if not en else "No results yet.")
        return "\n".join(lines)
    medals = ("🥇", "🥈", "🥉")
    for index, row in enumerate(rows, 1):
        medal = medals[index - 1] if index <= 3 else f"{index}."
        lines.append(f"{medal} {row['uid']} — {row['score']:,} {unit}")
    return "\n".join(lines)

def build_admin_stats_text():
    """Build an expanded, database-backed admin dashboard."""
    c = _conn()
    now = time.time()
    day = now - 86400
    week = now - 7 * 86400
    month = now - 30 * 86400

    total_users = c.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    joined_today = c.execute("SELECT COUNT(*) FROM users WHERE joined >= ?", (day,)).fetchone()[0]
    joined_week = c.execute("SELECT COUNT(*) FROM users WHERE joined >= ?", (week,)).fetchone()[0]
    joined_month = c.execute("SELECT COUNT(*) FROM users WHERE joined >= ?", (month,)).fetchone()[0]
    total_downloads = get_download_count()
    user_downloads = c.execute("SELECT COALESCE(SUM(downloads), 0) FROM users").fetchone()[0]
    favorites = c.execute("SELECT COUNT(*) FROM favorites").fetchone()[0]
    favorite_users = c.execute("SELECT COUNT(DISTINCT uid) FROM favorites").fetchone()[0]
    notifications_on = c.execute("SELECT COUNT(*) FROM fav_settings WHERE notifications_enabled=1").fetchone()[0]
    referrals = c.execute("SELECT COUNT(*) FROM referrals").fetchone()[0]
    banned = c.execute("SELECT COUNT(*) FROM banned").fetchone()[0]
    admins = c.execute("SELECT COUNT(*) FROM admins").fetchone()[0]
    arabic = c.execute("SELECT COUNT(*) FROM user_languages WHERE language='ar'").fetchone()[0]
    english = c.execute("SELECT COUNT(*) FROM user_languages WHERE language='en'").fetchone()[0]
    top_users = c.execute(
        "SELECT uid, downloads FROM users WHERE downloads > 0 ORDER BY downloads DESC LIMIT 3"
    ).fetchall()
    average = (total_downloads / total_users) if total_users else 0

    lines = [
        "✦ MANGA VIRUS | ADMIN ANALYTICS ✦",
        "",
        "👥 المستخدمون",
        f"├ الإجمالي: {total_users:,}",
        f"├ اليوم: +{joined_today:,}",
        f"├ آخر 7 أيام: +{joined_week:,}",
        f"└ آخر 30 يوماً: +{joined_month:,}",
        "",
        "📥 التحميلات",
        f"├ الإجمالي: {total_downloads:,}",
        f"├ المسجلّة حسب المستخدمين: {user_downloads:,}",
        f"└ المعدل لكل مستخدم: {average:.1f}",
        "",
        "⭐ التفاعل",
        f"├ عناصر المفضلة: {favorites:,}",
        f"├ مستخدمو المفضلة: {favorite_users:,}",
        f"├ إشعارات مفعّلة: {notifications_on:,}",
        f"└ الإحالات: {referrals:,}",
        "",
        "🛡️ الإدارة",
        f"├ المحظورون: {banned:,}",
        f"└ المشرفون الإضافيون: {admins:,}",
        "",
        "🌐 اللغة",
        f"├ العربية: {arabic:,}",
        f"└ English: {english:,}",
    ]
    if top_users:
        lines.extend(["", "🏆 الأكثر تحميلاً"])
        for index, row in enumerate(top_users, 1):
            lines.append(f"{index}. {row['uid']} — {row['downloads']:,} تحميل")

    lines.extend(["", f"🕒 آخر تحديث: {time.strftime('%Y-%m-%d %H:%M:%S')}"])
    return "\n".join(lines)


def get_admin_stats_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔄 تحديث الإحصائيات", callback_data="admin_stats")],
        [InlineKeyboardButton("🔙 رجوع", callback_data="sec_broadcast_stats")],
    ])

# ============ Favorites ============
def get_user_favs(uid):
    try: u = int(uid)
    except: return {"items": [], "notifications_enabled": True}
    c = _conn()
    nr = c.execute("SELECT notifications_enabled FROM fav_settings WHERE uid=?", (u,)).fetchone()
    if nr is None:
        _execute("INSERT OR IGNORE INTO fav_settings (uid, notifications_enabled) VALUES (?,1)", (u,)); notif = True
    else: notif = bool(nr["notifications_enabled"])
    items = []
    for r in c.execute("SELECT * FROM favorites WHERE uid=? ORDER BY rowid", (u,)).fetchall():
        items.append({"identifier": r["identifier"], "source": r["source"], "title": r["title"], "manga_url": r["manga_url"], "cover": r["cover"], "last_chapter": r["last_chapter"], "notify": bool(r["notify"])})
    return {"items": items, "notifications_enabled": notif}
def get_fav_items(uid): return get_user_favs(uid).get("items", [])
def get_favorites(uid): return get_fav_items(uid)
def set_notifications_enabled(uid, enabled):
    try: u = int(uid)
    except: return
    _execute("INSERT OR REPLACE INTO fav_settings (uid, notifications_enabled) VALUES (?,?)", (u, 1 if enabled else 0))
def is_notifications_enabled(uid):
    try: u = int(uid)
    except: return True
    row = _conn().execute("SELECT notifications_enabled FROM fav_settings WHERE uid=?", (u,)).fetchone()
    return bool(row["notifications_enabled"]) if row else True
def add_to_favorites(uid, title, ident, source, murl, cover, lch=None):
    try: u = int(uid)
    except: return False
    title = clean_manga_title(title, ident)
    with _write_lock:
        c = _conn()
        if c.execute("SELECT 1 FROM favorites WHERE uid=? AND identifier=? AND source=?", (u, ident, source)).fetchone(): return False
        c.execute("""INSERT INTO favorites (uid, identifier, source, title, manga_url, cover, last_chapter, notify) VALUES (?,?,?,?,?,?,?,1)""", (u, ident, source, title, murl, cover, lch))
        c.commit(); return True
def remove_from_favorites(uid, ident, source):
    try: u = int(uid)
    except: return False
    with _write_lock:
        c = _conn(); cur = c.execute("DELETE FROM favorites WHERE uid=? AND identifier=? AND source=?", (u, ident, source)); c.commit(); return cur.rowcount > 0
def is_favorite(uid, ident, source):
    try: u = int(uid)
    except: return False
    return _conn().execute("SELECT 1 FROM favorites WHERE uid=? AND identifier=? AND source=?", (u, ident, source)).fetchone() is not None
def set_fav_notify(uid, ident, source, notify):
    try: u = int(uid)
    except: return False
    with _write_lock:
        c = _conn(); cur = c.execute("UPDATE favorites SET notify=? WHERE uid=? AND identifier=? AND source=?", (1 if notify else 0, u, ident, source)); c.commit(); return cur.rowcount > 0
def get_fav_notify(uid, ident, source):
    try: u = int(uid)
    except: return True
    row = _conn().execute("SELECT notify FROM favorites WHERE uid=? AND identifier=? AND source=?", (u, ident, source)).fetchone()
    return bool(row["notify"]) if row else True
def set_fav_last_chapter(uid, ident, source, lch):
    try: u = int(uid)
    except: return
    _execute("UPDATE favorites SET last_chapter=? WHERE uid=? AND identifier=? AND source=?", (lch, u, ident, source))
def cleanup_empty_favorites():
    with _write_lock:
        c = _conn(); cur = c.execute("DELETE FROM fav_settings WHERE uid NOT IN (SELECT DISTINCT uid FROM favorites)"); c.commit(); return cur.rowcount
def count_total_favorites(): return _conn().execute("SELECT COUNT(*) FROM favorites").fetchone()[0]

# ============ Daily Usage ============
def get_daily_usage(uid):
    try: u = int(uid)
    except: return {"last_reset": time.time(), "used": 0, "bonus": 0, "reset_expires": 0, "merge_used": 0, "merge_bonus": 0, "single_reset_at": 0, "merge_reset_at": 0}
    now = time.time(); c = _conn()
    row = c.execute("SELECT * FROM daily_usage WHERE uid=?", (u,)).fetchone()
    if not row:
        _execute("INSERT INTO daily_usage (uid, last_reset, used, bonus, reset_expires, merge_used, merge_bonus, single_reset_at, merge_reset_at) VALUES (?,?,0,0,0,0,0,0,0)", (u, now))
        return {"last_reset": now, "used": 0, "bonus": 0, "reset_expires": 0, "merge_used": 0, "merge_bonus": 0, "single_reset_at": 0, "merge_reset_at": 0}
    if row["reset_expires"] and now >= row["reset_expires"]:
        _execute("UPDATE daily_usage SET last_reset=?, used=0, bonus=0, reset_expires=0, merge_used=0, merge_bonus=0, single_reset_at=0, merge_reset_at=0 WHERE uid=?", (now, u))
        _trigger_notify(u, "both"); row = c.execute("SELECT * FROM daily_usage WHERE uid=?", (u,)).fetchone()
    if row["single_reset_at"] and now >= row["single_reset_at"]:
        base = settings.get("daily_reward_amount", 100)
        new_used = max(0, int(row["used"]) - base)
        _execute("UPDATE daily_usage SET used=?, single_reset_at=0 WHERE uid=?", (new_used, u))
        _trigger_notify(u, "single"); row = c.execute("SELECT * FROM daily_usage WHERE uid=?", (u,)).fetchone()
    if row["merge_reset_at"] and now >= row["merge_reset_at"]:
        mbase = settings.get("merge_daily_limit", 50)
        new_used = max(0, int(row["merge_used"]) - mbase)
        _execute("UPDATE daily_usage SET merge_used=?, merge_reset_at=0 WHERE uid=?", (new_used, u))
        _trigger_notify(u, "merge"); row = c.execute("SELECT * FROM daily_usage WHERE uid=?", (u,)).fetchone()
    if (not row["merge_reset_at"]) and (not row["reset_expires"] or row["reset_expires"] <= now):
        mbase_chk = settings.get("merge_daily_limit", 50); mbonus_chk = int(row["merge_bonus"])
        merge_remaining = (mbase_chk + mbonus_chk) - int(row["merge_used"])
        if mbase_chk > 0 and 0 <= merge_remaining < 2:
            interval = settings.get("daily_reward_interval", 86400)
            _execute("UPDATE daily_usage SET merge_reset_at=? WHERE uid=?", (now + interval, u))
            row = c.execute("SELECT * FROM daily_usage WHERE uid=?", (u,)).fetchone()
    if (not row["single_reset_at"]) and (not row["reset_expires"] or row["reset_expires"] <= now):
        base_chk = settings.get("daily_reward_amount", 100); bonus_chk = int(row["bonus"])
        single_remaining = (base_chk + bonus_chk) - int(row["used"])
        if base_chk > 0 and 0 <= single_remaining < 1:
            interval = settings.get("daily_reward_interval", 86400)
            _execute("UPDATE daily_usage SET single_reset_at=? WHERE uid=?", (now + interval, u))
            row = c.execute("SELECT * FROM daily_usage WHERE uid=?", (u,)).fetchone()
    return {"last_reset": row["last_reset"], "used": row["used"], "bonus": row["bonus"], "reset_expires": row["reset_expires"], "merge_used": row["merge_used"], "merge_bonus": row["merge_bonus"], "single_reset_at": row["single_reset_at"], "merge_reset_at": row["merge_reset_at"]}
def get_user_base(uid):
    rec = get_daily_usage(uid)
    if rec.get("reset_expires", 0) > time.time(): return 0
    return settings.get("daily_reward_amount", 100)
def get_daily_remaining(uid): return float('inf')
def add_bonus(uid, amount):
    try: u = int(uid)
    except: return
    get_daily_usage(u); _execute("UPDATE daily_usage SET bonus = bonus + ? WHERE uid=?", (amount, u))
def refund_chapter(uid):
    try: u = int(uid)
    except: return
    get_daily_usage(u); _execute("UPDATE daily_usage SET used = MAX(0, used - 1) WHERE uid=?", (u,))
def try_deduct_chapter(uid, count=1): return True, -1
def get_merge_base(uid):
    rec = get_daily_usage(uid)
    if rec.get("reset_expires", 0) > time.time(): return 0
    return settings.get("merge_daily_limit", 50)
def get_merge_remaining(uid):
    rec = get_daily_usage(uid)
    return max(0, (get_merge_base(uid) + int(rec.get("merge_bonus", 0))) - int(rec.get("merge_used", 0)))
def add_merge_bonus(uid, amount):
    try: u = int(uid)
    except: return
    get_daily_usage(u); _execute("UPDATE daily_usage SET merge_bonus = merge_bonus + ? WHERE uid=?", (amount, u))
def refund_merge(uid, count):
    try: u = int(uid)
    except: return
    get_daily_usage(u); _execute("UPDATE daily_usage SET merge_used = MAX(0, merge_used - ?) WHERE uid=?", (count, u))
def try_deduct_merge(uid, count=1):
    rec = get_daily_usage(uid)
    mbase = 0 if rec.get("reset_expires", 0) > time.time() else settings.get("merge_daily_limit", 50)
    mbonus = int(rec.get("merge_bonus", 0)); total = mbase + mbonus
    remaining = total - int(rec.get("merge_used", 0))
    if remaining < count: return False, remaining
    new_used = int(rec.get("merge_used", 0)) + count
    new_remaining = total - new_used
    should_start = ((mbase > 0 and new_used >= mbase) or (new_remaining < 2))
    if should_start and not rec.get("merge_reset_at"):
        interval = settings.get("daily_reward_interval", 86400)
        _execute("UPDATE daily_usage SET merge_used = ?, merge_reset_at = ? WHERE uid=?", (new_used, time.time() + interval, int(uid)))
    else:
        _execute("UPDATE daily_usage SET merge_used = ? WHERE uid=?", (new_used, int(uid)))
    return True, new_remaining
def reset_user_balance(uid):
    try: u = int(uid)
    except: return
    interval = settings.get("daily_reward_interval", 86400); now = time.time()
    _execute("""INSERT OR REPLACE INTO daily_usage (uid, last_reset, used, bonus, reset_expires, merge_used, merge_bonus, single_reset_at, merge_reset_at) VALUES (?,?,0,0,?,0,0,0,0)""", (u, now, now + interval))
def reset_all_balances():
    interval = settings.get("daily_reward_interval", 86400); now = time.time()
    with _write_lock:
        c = _conn(); count = c.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        c.execute("""INSERT OR REPLACE INTO daily_usage (uid, last_reset, used, bonus, reset_expires, merge_used, merge_bonus, single_reset_at, merge_reset_at) SELECT uid, ?, 0, 0, ?, 0, 0, 0, 0 FROM users""", (now, now + interval))
        c.commit(); return count
def get_time_until_reset(uid=None, kind="single"):
    interval = settings.get("daily_reward_interval", 86400); now = time.time()
    if uid:
        rec = get_daily_usage(uid)
        if kind == "single":
            t_target = rec.get("single_reset_at", 0)
            if not t_target or t_target <= now: return 0, 0, 0
        elif kind == "merge":
            t_target = rec.get("merge_reset_at", 0)
            if not t_target or t_target <= now: return 0, 0, 0
        else:
            re_ = rec.get("reset_expires", 0)
            t_target = re_ if (re_ and re_ > now) else (rec.get("last_reset", now) + interval)
        end = t_target
    else: end = now + interval
    delta = max(0, end - now); t = int(delta)
    h, rem = divmod(t, 3600); m, s = divmod(rem, 60); return h, m, s


# ============ Referrals ============
def already_referred(nid):
    try: n = int(nid)
    except: return None
    row = _conn().execute("SELECT owner_id FROM referrals WHERE referred_id=?", (n,)).fetchone()
    return str(row["owner_id"]) if row else None
def add_referral(oid, nid):
    try: o, n = int(oid), int(nid)
    except: return
    _execute("INSERT OR IGNORE INTO referrals (owner_id, referred_id, ts, rewarded) VALUES (?,?,?,0)", (o, n, time.time()))
def mark_rewarded(oid, nid):
    try: o, n = int(oid), int(nid)
    except: return False
    with _write_lock:
        c = _conn(); cur = c.execute("UPDATE referrals SET rewarded=1 WHERE owner_id=? AND referred_id=? AND rewarded=0", (o, n)); c.commit(); return cur.rowcount > 0
def get_referral_link(uid):
    return f"https://t.me/{BOT_USERNAME}?start=ref_{uid}" if BOT_USERNAME else f"https://t.me/?start=ref_{uid}"

# ============ Bots ============
def add_bot_token(token, name, by, target_id=None):
    if not re.match(r'^\d{8,12}:[A-Za-z0-9_-]{30,50}$', token): return False, "صيغة خاطئة", None
    c = _conn()
    existing = c.execute("SELECT name FROM bots WHERE token=?", (token,)).fetchone()
    if existing: return False, f"موجود: {existing['name']}", None
    bid = token.split(":")[0]
    _execute("""INSERT INTO bots (bid, token, name, target_id, added, added_by, last_sent) VALUES (?,?,?,?,?,?,0)""", (bid, token, name, target_id, time.time(), by))
    return True, "تم", bid
def remove_bot_token(bid):
    with _write_lock:
        c = _conn(); row = c.execute("SELECT * FROM bots WHERE bid=?", (bid,)).fetchone()
        if not row: return False, None
        c.execute("DELETE FROM bots WHERE bid=?", (bid,)); c.commit(); return True, dict(row)
def get_all_bots():
    return {r["bid"]: {"token": r["token"], "name": r["name"], "target_id": r["target_id"], "added": r["added"], "added_by": r["added_by"], "last_sent": r["last_sent"]} for r in _conn().execute("SELECT * FROM bots").fetchall()}
def update_bot_last_sent(bid, ts): _execute("UPDATE bots SET last_sent=? WHERE bid=?", (ts, bid))

# ============ Admins ============
def add_added_admin(uid):
    try: u = int(uid)
    except: return False, "معرّف خاطئ"
    if u in ADMINS: return False, "أدمن أساسي"
    with _write_lock:
        c = _conn()
        if c.execute("SELECT 1 FROM admins WHERE uid=?", (u,)).fetchone(): return False, "موجود"
        c.execute("INSERT INTO admins (uid) VALUES (?)", (u,)); c.commit(); return True, "تم"
def remove_added_admin(uid):
    try: u = int(uid)
    except: return False
    with _write_lock:
        c = _conn(); cur = c.execute("DELETE FROM admins WHERE uid=?", (u,)); c.commit(); return cur.rowcount > 0
def get_all_added_admins(): return [r["uid"] for r in _conn().execute("SELECT uid FROM admins").fetchall()]
def is_added_admin(uid):
    try: u = int(uid)
    except: return False
    return _conn().execute("SELECT 1 FROM admins WHERE uid=?", (u,)).fetchone() is not None
def is_main_admin(uid): return uid in ADMINS
def is_admin_any(uid): return uid in ADMINS or is_added_admin(uid)

# ============ Banned ============
def is_banned(uid):
    try: u = int(uid)
    except: return False
    return _conn().execute("SELECT 1 FROM banned WHERE uid=?", (u,)).fetchone() is not None
def ban_user(uid):
    try: u = int(uid)
    except: return False
    with _write_lock:
        c = _conn()
        if c.execute("SELECT 1 FROM banned WHERE uid=?", (u,)).fetchone(): return False
        c.execute("INSERT INTO banned (uid) VALUES (?)", (u,)); c.commit(); return True
def unban_user(uid):
    try: u = int(uid)
    except: return False
    with _write_lock:
        c = _conn(); cur = c.execute("DELETE FROM banned WHERE uid=?", (u,)); c.commit(); return cur.rowcount > 0
def get_all_banned(): return [r["uid"] for r in _conn().execute("SELECT uid FROM banned").fetchall()]

# ============ Backup ============
def backup_to(target_path):
    if os.path.exists(target_path):
        try: os.remove(target_path)
        except: pass
    src = _conn(); dst = sqlite3.connect(target_path)
    try:
        with dst: src.backup(dst)
    finally: dst.close()
    ok, err = _validate_db_file(target_path)
    if not ok:
        try: os.remove(target_path)
        except: pass
        raise RuntimeError(f"فشل: {err}")
def restore_from(src_path):
    ok, err = _validate_db_file(src_path)
    if not ok: raise RuntimeError(f"غير صالح: {err}")
    if hasattr(_local, "conn"):
        try: _local.conn.close()
        except: pass
        try: del _local.conn
        except: pass
    src = sqlite3.connect(src_path); dst = sqlite3.connect(DB_PATH)
    try:
        with dst: src.backup(dst)
    finally: src.close(); dst.close()
    _conn(); _init_db()

# ============ Gift Links ============
def create_gift_link(single, merge, max_users, expires_at, created_by, mode='auto'):
    code = secrets.token_urlsafe(9).replace("-","").replace("_","")[:10]
    _execute("""INSERT INTO gift_links (code, single_amount, merge_amount, max_users, used_count, created_by, created_at, expires_at, active, post_mode) VALUES (?,?,?,?,0,?,?,?,1,?)""",
             (code, single, merge, max_users, created_by, time.time(), expires_at, mode))
    return code
def get_gift_link(code):
    row = _conn().execute("SELECT * FROM gift_links WHERE code=? AND active=1", (code,)).fetchone()
    return dict(row) if row else None
def get_all_gift_links():
    return [dict(r) for r in _conn().execute("SELECT * FROM gift_links WHERE active=1 ORDER BY created_at DESC").fetchall()]
def delete_gift_link(code):
    with _write_lock:
        c = _conn(); cur = c.execute("UPDATE gift_links SET active=0 WHERE code=?", (code,)); c.commit(); return cur.rowcount > 0
def has_claimed_gift(code, uid):
    return _conn().execute("SELECT 1 FROM gift_claims WHERE code=? AND uid=?", (code, uid)).fetchone() is not None
def set_gift_allowed_users(code, uids):
    _execute("UPDATE gift_links SET allowed_users=? WHERE code=?", (json.dumps(uids) if uids else None, code))
def get_gift_allowed_users(code):
    row = _conn().execute("SELECT allowed_users FROM gift_links WHERE code=?", (code,)).fetchone()
    if not row or not row["allowed_users"]: return []
    try: return json.loads(row["allowed_users"])
    except: return []
def clear_gift_allowed_users(code):
    _execute("UPDATE gift_links SET allowed_users=NULL WHERE code=?", (code,))
def set_gift_channel(code, channel_id):
    _execute("UPDATE gift_links SET channel_id=?, channel_message_id=NULL, next_post_at=0, post_enabled=0 WHERE code=?", (channel_id, code))
def toggle_gift_post(code):
    row = _conn().execute("SELECT post_enabled, channel_id, post_mode FROM gift_links WHERE code=?", (code,)).fetchone()
    if not row: return None
    mode = row["post_mode"] or 'auto'
    if mode == 'auto' and not row["channel_id"]: return None
    new_val = 0 if row["post_enabled"] else 1
    _execute("UPDATE gift_links SET post_enabled=?, next_post_at=0 WHERE code=?", (new_val, code)); return new_val
def set_gift_interval(code, hours):
    _execute("UPDATE gift_links SET post_interval_hours=?, next_post_at=0 WHERE code=?", (hours, code))
def set_gift_post_mode(code, mode):
    if mode not in ('auto', 'manual'): return False
    _execute("UPDATE gift_links SET post_mode=?, next_post_at=0 WHERE code=?", (mode, code)); return True
def claim_gift(code, uid):
    link = get_gift_link(code)
    if not link: return 'not_found', None
    if link.get('allowed_users'):
        try:
            if uid not in json.loads(link['allowed_users']): return 'not_allowed', link
        except: pass
    if has_claimed_gift(code, uid): return 'already', link
    if time.time() > link['expires_at']: return 'expired', link
    if link['used_count'] >= link['max_users']: return 'limit', link
    if link['single_amount'] > 0: add_bonus(uid, link['single_amount'])
    if link['merge_amount'] > 0: add_merge_bonus(uid, link['merge_amount'])
    with _write_lock:
        c = _conn()
        c.execute("INSERT OR IGNORE INTO gift_claims (code, uid, claimed_at) VALUES (?,?,?)", (code, uid, time.time()))
        c.execute("UPDATE gift_links SET used_count = used_count + 1 WHERE code=?", (code,)); c.commit()
    link = get_gift_link(code); return 'ok', link

async def delete_gift_channel_msg(client, channel_id, message_id):
    if not channel_id or not message_id: return
    try: await client.delete_messages(channel_id, message_id)
    except Exception as e:  pass

async def _delayed_gift_delete(client, code, delay=60):
    _execute("UPDATE gift_links SET delete_scheduled_at=? WHERE code=?", (time.time() + delay, code))
    await asyncio.sleep(delay)
    try:
        row = _conn().execute("SELECT channel_id, channel_message_id FROM gift_links WHERE code=?", (code,)).fetchone()
        if not row: return
        if row["channel_message_id"]:
            await delete_gift_channel_msg(client, row["channel_id"], row["channel_message_id"])
            _execute("UPDATE gift_links SET channel_message_id=NULL, delete_scheduled_at=0 WHERE code=?", (code,))
    except Exception as e:  pass

async def publish_gift_now(client, admin_uid, code):
    link = get_gift_link(code)
    if not link: return False, '⚠️ الرابط غير موجود', None
    if link['expires_at'] <= time.time(): return False, '⏰ انتهت الصلاحية', None
    mode = link.get('post_mode') or 'auto'
    old_code = link['code']; old_mid = link.get('channel_message_id'); old_channel = link.get('channel_id')
    new_code = secrets.token_urlsafe(9).replace("-","").replace("_","")[:10]
    _execute("""INSERT INTO gift_links 
        (code, single_amount, merge_amount, max_users, used_count, created_by, created_at, expires_at, active,
         allowed_users, channel_id, channel_message_id, post_enabled, post_interval_hours, next_post_at, post_mode)
        VALUES (?,?,?,?,0,?,?,?,1,?,?,?,?,?,?,?)""",
        (new_code, link['single_amount'], link['merge_amount'], link['max_users'],
         link['created_by'], time.time(), link['expires_at'],
         link.get('allowed_users'), old_channel, None,
         1 if link.get('post_enabled') else 0,
         link.get('post_interval_hours') or 2, 0, mode))
    _execute("DELETE FROM gift_links WHERE code=?", (old_code,))
    _execute("DELETE FROM gift_claims WHERE code=?", (old_code,))
    if old_mid and old_channel:
        try: await client.delete_messages(old_channel, old_mid)
        except: pass
    bot_user = BOT_USERNAME or "bot"
    url = f"https://t.me/{bot_user}?start=gift_{new_code}"
    interval = link.get('post_interval_hours') or 2
    if mode == 'manual':
        try:
            await client.send_message(admin_uid,
                f"🎁 رابط هدية جديد\n\n🔗 {url}\n\n"
                f"📖 فردي: {link['single_amount']}\n🧩 دمج: {link['merge_amount']}\n"
                f"👥 حد: {link['max_users']}\n"
                f"⏰ ينتهي: {time.strftime('%Y-%m-%d %H:%M', time.localtime(link['expires_at']))}\n\n"
                f"💡 انسخ الرابط وانشره:",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("📤 مشاركة", url=f"https://t.me/share/url?url={quote(url)}&text={quote('🎁 هدية!')}")],
                    [InlineKeyboardButton("⚙️ إدارة", callback_data=f"admin_gift_manage_{new_code}")],
                    [InlineKeyboardButton("❌ Close" if en else "❌ إغلاق", callback_data="close_list")]]))
            return True, None, new_code
        except Exception as e:
            return False, f'فشل: {e}', None
    if not old_channel:
        _execute("DELETE FROM gift_links WHERE code=?", (new_code,))
        return False, '📢 لم تحدد قناة', None
    parts = ["🎁 هدية فصول مجانية!\n"]
    if link["single_amount"] > 0: parts.append(f"📖 فصول مفردة: {link['single_amount']}")
    if link["merge_amount"] > 0: parts.append(f"🧩 فصول مدمجة: {link['merge_amount']}")
    parts.append(f"\n👥 متبقٍ: {link['max_users']}")
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("🎁 استلم الآن", url=url)]])
    try:
        m = await client.send_message(old_channel, "\n".join(parts), reply_markup=kb, disable_notification=True)
    except Exception as e:
        pass
        _execute("DELETE FROM gift_links WHERE code=?", (new_code,))
        return False, f'فشل النشر: {e}', None
    _execute("UPDATE gift_links SET channel_message_id=?, next_post_at=? WHERE code=?", (m.message_id, time.time() + interval * 3600, new_code))
    return True, None, new_code

async def _process_gift_claim(client, cid, uid, code):
    status, link = claim_gift(code, uid)
    if status == 'ok':
        parts = [translate_ui_text(uid, "🎉 مبروك! حصلت على هدية\n\n")]
        if link['single_amount'] > 0: parts.append(translate_ui_text(uid, f"📖 فصول مفردة: +{link['single_amount']}\n"))
        if link['merge_amount'] > 0: parts.append(translate_ui_text(uid, f"🧩 فصول مدمجة: +{link['merge_amount']}\n"))
        await client.send_message(cid, "".join(parts))
        admin_id = link.get('created_by')
        if admin_id:
            try:
                u = await client.get_chat(uid); uname = f"@{u.username}" if u.username else (u.first_name or str(uid))
                await client.send_message(admin_id,
                    f"🔔 دخل شخص عبر رابط الهدية\n\n🔗 {link['code']}\n👤 {uname} ({uid})\n"
                    f"📊 {link['used_count']}/{link['max_users']}",
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⚙️ إدارة", callback_data=f"admin_gift_manage_{link['code']}")]]))
            except: pass
        if link['used_count'] >= link['max_users'] and link.get('channel_message_id'):
            asyncio.create_task(_delayed_gift_delete(client, code, 60))
    elif status == 'not_found': await client.send_message(cid, translate_ui_text(uid, "❌ رابط غير موجود أو محذوف"))
    elif status == 'not_allowed': await client.send_message(cid, translate_ui_text(uid, "🔒 مخصص لمستخدمين معينين"))
    elif status == 'expired':
        await client.send_message(cid, translate_ui_text(uid, "⏰ انتهت مدة الرابط، اسف"))
        if link and link.get('channel_message_id'): asyncio.create_task(_delayed_gift_delete(client, code, 60))
    elif status == 'limit':
        await client.send_message(cid, translate_ui_text(uid, "⚠️ وصل للحد الأقصى، اسف"))
        if link and link.get('channel_message_id'): asyncio.create_task(_delayed_gift_delete(client, code, 60))
    elif status == 'already': await client.send_message(cid, translate_ui_text(uid, "ℹ️ استلمت من هذا الرابط مسبقاً"))

# ============ أدوات ============
def clean_url(s):
    if not s: return s
    return re.sub(r'\s+','',s).replace('\\','')
def sort_urls_by_number(urls):
    def k(u_):
        fn=u_.split("?")[0].rstrip("/").split("/")[-1]; m=re.search(r'(\d+)',fn); return int(m.group(1)) if m else 999999999
    seen=set(); uniq=[]
    for u in urls:
        if u not in seen: seen.add(u); uniq.append(u)
    uniq.sort(key=k); return uniq
def clean_manga_title(title,identifier):
    if not title: return identifier.replace("-"," ").title()
    t=title.strip()
    if t.lower() in ["access denied", "just a moment...", "attention required!", "forbidden", "404 not found", "غير معروف", "lava scans", "lavascans"]:
        return identifier.replace("-"," ").title()
    t=re.sub(r'^\s*مانجا\s+','',t); t=re.sub(r'^\s*مانها\s+','',t); t=re.sub(r'^\s*مانهوا\s+','',t)
    t=re.sub(r'\s+مترجمة\s*$','',t); t=re.sub(r'\s+مترجم\s*$','',t)
    for p in [r'مانجا\s*(?:اون|ون)\s*لاين',r'(?:اون|ون)\s*لاين',r'اونلاين',r'ونلاين',r'Team-?[Xx]',r'تيم\s*اكس',r'غير معروف', r'lava\s*scans']:
        t=re.sub(r'\s*[-|•]\s*'+p+r'.*$','',t,flags=re.I).strip(); t=re.sub(p,'',t,flags=re.I).strip()
    t=re.sub(r'^[\s\-|:•]+','',t); t=re.sub(r'[\s\-|:•]+$','',t)
    return t.strip() or identifier.replace("-"," ").title()
def make_quote(text):
    if not text: return text
    # Normalize old/custom captions, then put the quote on its own lines.
    clean = str(text).replace("**", "").strip()
    clean = re.sub(r"(?is)^\s*<blockquote(?:\s+[^>]*)?>\s*|\s*</blockquote>\s*$", "", clean)
    clean = re.sub(r"(?m)^\s*>\s?", "", clean).strip()
    return f"<blockquote>\n{clean}\n</blockquote>"
def build_caption(template_key,**kwargs):
    try:
        template=settings.get(template_key,"")
        kwargs.update({"date":time.strftime("%Y-%m-%d"),"time":time.strftime("%H:%M")})
        result = template.format(**kwargs)
        return make_quote(result) if template_key == "single_caption" else result
    except Exception as e: return ""
def _chapter_tracking_value(chapter):
    if not isinstance(chapter, dict):
        return str(chapter or "")
    # Keep title/number first to remain compatible with checkpoints saved by older bot versions.
    return str(
        chapter.get("title")
        or chapter.get("number")
        or chapter.get("chapter_number")
        or chapter.get("id")
        or chapter.get("url")
        or ""
    )

def _chapter_display_value(chapter):
    if not isinstance(chapter, dict):
        return str(chapter or "فصل جديد")
    return str(
        chapter.get("title")
        or chapter.get("number")
        or chapter.get("chapter_number")
        or chapter.get("name")
        or "فصل جديد"
    )

def get_latest_chapter_info(source, ident, murl):
    """Read the newest chapter from the active Manga Engine source adapter."""
    api = get_source(source)
    info = api.get_details(murl or ident)
    chapters = (info or {}).get("chapters") or []
    return _chapter_tracking_value(chapters[0]) if chapters else "0"

def get_latest_chapter_number(source, ident, murl):
    api = get_source(source)
    info = api.get_details(murl or ident)
    chapters = (info or {}).get("chapters") or []
    if not chapters:
        return 0
    display = _chapter_display_value(chapters[0])
    match = re.search(r"(\d+(?:\.\d+)?)", display)
    return float(match.group(1)) if match else 0

_notify_callback = None
def set_notify_callback(cb):
    global _notify_callback; _notify_callback = cb
def _trigger_notify(uid, kind="both"):
    if not _notify_callback: return
    try: asyncio.get_running_loop().create_task(_notify_callback(uid, kind))
    except RuntimeError: pass
async def _send_renewal_notify(uid, kind="both"):
    try:
        parts = [translate_ui_text(uid, "🎁 تم تجديد رصيدك!\n\n")]
        if kind in ("single", "both"): parts.append(translate_ui_text(uid, f"📖 فصول مفردة: {settings.get('daily_reward_amount',100)}\n"))
        if kind in ("merge", "both"): parts.append(translate_ui_text(uid, f"🧩 فصول مدمجة: {settings.get('merge_daily_limit',50)}\n"))
        if len(parts) > 1: await app.send_message(uid, "".join(parts))
    except: pass
set_notify_callback(_send_renewal_notify)

# تم حذف محرك تحويل الصور وواجهات PDF الخارجية.

# ============ المصادر ============
def create_chapters_markup(chs,page=0,ident=None,src="mangalik",uid=None):
    # Always expose the complete chapter list, including when opened from latest updates.
    latest_mode = bool(uid is not None and user_data.get(uid,{}).get("latest_mode"))
    per = 10
    total = max(1, math.ceil(len(chs) / per))
    page = max(0, min(int(page or 0), total - 1))
    s = page * per
    cur = chs[s:s + per]

    kb, row = [], []
    src_short = source_code(src)
    for i, ch in enumerate(cur):
        idx = s + i
        d = str(ch.get("display_text") or ch.get("number") or ch.get("num_str") or ch.get("title") or "?")[:12]
        row.append(InlineKeyboardButton(f"📖 {d}", callback_data=f"ch_{src_short}_{idx}"))
        if len(row) == 4:
            kb.append(row)
            row = []
    if row:
        kb.append(row)

    # Navigation is available in every mode: previous/next and first/last.
    nav = []
    en = get_user_language(uid) == "en" if uid is not None else False
    if page > 0:
        nav.append(InlineKeyboardButton("⬅️ Previous" if en else "⬅️ السابق", callback_data=f"pg_{src_short}_{page-1}"))
    if page < total - 1:
        nav.append(InlineKeyboardButton("Next ➡️" if en else "التالي ➡️", callback_data=f"pg_{src_short}_{page+1}"))
    if nav:
        kb.append(nav)

    ends = []
    if page > 0:
        ends.append(InlineKeyboardButton("⏮ First chapter" if en else "⏮ أول فصل", callback_data=f"f_{src_short}"))
    if page < total - 1:
        ends.append(InlineKeyboardButton("Last chapter ⏭" if en else "آخر فصل ⏭", callback_data=f"l_{src_short}"))
    if ends:
        kb.append(ends)

    if uid is not None:
        if is_favorite(uid, ident, src):
            kb.append([InlineKeyboardButton("🗑️ Remove from favorites" if en else "🗑️ إزالة من المفضلة", callback_data=f"fav_remove_{src_short}")])
            kb.append([InlineKeyboardButton(("🔔 Notifications enabled" if get_fav_notify(uid, ident, src) else "🔕 Notifications disabled") if en else ("🔔 الإشعارات مفعلة" if get_fav_notify(uid, ident, src) else "🔕 الإشعارات معطلة"), callback_data=f"toggle_notify_{src_short}")])
        else:
            kb.append([InlineKeyboardButton("⭐ Add to favorites" if en else "⭐ إضافة للمفضلة", callback_data=f"fav_add_{src_short}")])

    kb.append([InlineKeyboardButton("🧩 Merge chapters" if en else "🧩 دمج الفصول", callback_data=f"mrg_{src_short}")])
    if ident and BOT_USERNAME:
        kb.append([InlineKeyboardButton("🔗 Share manga" if en else "🔗 مشاركة المانجا", callback_data=f"share_manga_{src_short}")])
    if latest_mode:
        latest_source = str(user_data.get(uid, {}).get("latest_source_id") or src)
        kb.append([InlineKeyboardButton("⬅️ Latest chapter sources" if en else "⬅️ مصادر أحدث الفصول", callback_data=f"latest_src_{source_code(latest_source)}")])
        kb.append([InlineKeyboardButton("🏠 Main menu" if en else "🏠 القائمة الرئيسية", callback_data="latest_home")])
    kb.append([InlineKeyboardButton("🔄 Refresh" if en else "🔄 تحديث", callback_data=f"rf_{src_short}"), InlineKeyboardButton("❌ Close" if get_user_language(uid)=="en" else "❌ إغلاق", callback_data="close_list")])
    return InlineKeyboardMarkup(kb), page, total

def pack_share_url(url):
    raw = zlib.compress(str(url).encode("utf-8"), 9)
    return "z" + base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

def unpack_share_url(token):
    if str(token).startswith("z"):
        value = str(token)[1:]
        value += "=" * (-len(value) % 4)
        try:
            return zlib.decompress(base64.urlsafe_b64decode(value.encode("ascii"))).decode("utf-8")
        except Exception:
            pass
    return unquote(str(token))

def create_manga_share_code(source, identifier):
    """Create a compact, persistent deep-link code for sharing one manga."""
    for _ in range(8):
        code = secrets.token_urlsafe(6).rstrip("=")
        try:
            _execute(
                "INSERT INTO manga_share_links (code, source, identifier, created_at) VALUES (?, ?, ?, ?)",
                (code, str(source), str(identifier), time.time())
            )
            return code
        except sqlite3.IntegrityError:
            continue
    raise RuntimeError("تعذر إنشاء رابط مشاركة قصير")

def get_manga_share(code):
    row = _execute(
        "SELECT source, identifier FROM manga_share_links WHERE code=?",
        (str(code),)
    ).fetchone()
    return dict(row) if row else None

def create_fav_list_markup(uid):
    favs=get_favorites(uid); n=is_notifications_enabled(uid)
    en = get_user_language(uid) == "en"
    tt=("🔔 Notifications enabled" if n else "🔕 Notifications disabled") if en else ("🔔 الإشعارات مفعلة" if n else "🔕 الإشعارات معطلة")
    if not favs:
        return InlineKeyboardMarkup([[InlineKeyboardButton(tt,callback_data="toggle_notifications"), InlineKeyboardButton("❌ Close" if en else "❌ إغلاق",callback_data="close_list")]]),("Enabled" if n else "Disabled") if en else ("مفعلة" if n else "معطلة"),0
    kb=[]
    for i, f in enumerate(favs):
        kb.append([InlineKeyboardButton(f"📖 {clean_manga_title(f.get('title',''),f.get('identifier',''))[:35]}",callback_data=f"fav_open_{i}")])
    kb.append([InlineKeyboardButton(tt,callback_data="toggle_notifications"), InlineKeyboardButton("❌ Close" if en else "❌ إغلاق",callback_data="close_list")])
    return InlineKeyboardMarkup(kb),("Enabled" if n else "Disabled") if en else ("مفعلة" if n else "معطلة"),len(favs)


def _favorites_caption(uid, count):
    en = get_user_language(uid) == "en"
    enabled = is_notifications_enabled(uid)
    status = ("🔔 Chapter notifications: ON" if enabled else "🔕 Chapter notifications: OFF") if en else ("🔔 إشعارات الفصول: مفعّلة" if enabled else "🔕 إشعارات الفصول: متوقفة")
    if count == 0:
        if en:
            return "⭐ My Favorites\n\nYour library is empty for now.\nSave any manga using the ⭐ Add to Favorites button and it will appear here.\n\n" + status
        return "⭐ مكتبتي المفضّلة\n\n📚 لا توجد أعمال محفوظة حتى الآن.\nأضف أي مانجا إلى المفضّلة من زر ⭐ إضافة للمفضّلة، وستظهر هنا لتصل إليها بسرعة.\n\n" + status
    if en:
        return f"⭐ My Favorites ({count})\n\n📚 Your saved manga are listed below. Choose a title to open it.\n\n{status}"
    return f"⭐ مكتبتي المفضّلة ({count})\n\n📚 هذه الأعمال التي حفظتها. اختر عنواناً لفتح المانجا ومتابعة فصولها.\n\n{status}"

async def download_image_bytesio(url,referer=None):
    if not url: return None
    url=clean_url(url)
    base_h={"User-Agent":"Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 Chrome/139.0.0.0 Mobile Safari/537.36", "Accept":"image/avif,image/webp,image/apng,image/*,*/*;q=0.8"}
    for ref in [referer,None]:
        hh=dict(base_h)
        if ref: hh["Referer"]=ref
        try:
            async with aiohttp.ClientSession(headers=hh) as s:
                async with s.get(url,timeout=15,allow_redirects=True) as r:
                    if r.status!=200: continue
                    d=await r.read()
                    if d and len(d)>=200: return io.BytesIO(d)
        except: pass
    try:
        cs=cloudscraper.create_scraper(); hd=dict(base_h)
        if referer: hd["Referer"]=referer
        cs.headers.update(hd)
        r=cs.get(url,timeout=20,allow_redirects=True)
        if r.status_code==200 and len(r.content)>=200: return io.BytesIO(r.content)
    except: pass
    return None

def format_manga_bio(description):
    """Render the source-provided manga bio as a Telegram blockquote."""
    description = str(description or "").strip()
    return f"<blockquote>{html.escape(description)}</blockquote>" if description else ""


async def send_cover_message(msg,cover,text,markup,referer=None):
    text = translate_ui_text(msg.chat.id, text)
    if cover:
        for rf in [referer,None]:
            try:
                cb=await download_image_bytesio(cover,referer=rf)
                if cb: return await msg.reply_photo(photo=cb,caption=text,reply_markup=markup,parse_mode="HTML")
            except: pass
    return await msg.reply_text(text,reply_markup=markup,parse_mode="HTML")

async def safe_edit_fresh_text(client, msg, chat_id, text, markup=None):
    """Show a text-only screen; never leave an old manga cover behind a list."""
    text = translate_ui_text(chat_id, text)
    if msg.photo or msg.video or msg.document or msg.animation:
        try:
            await msg.delete()
        except Exception:
            pass
        return await client.send_message(chat_id=chat_id, text=text, reply_markup=markup)
    return await safe_edit(msg, text, markup)


async def safe_edit(msg,text,markup=None):
    text = translate_ui_text(msg.chat.id, text)
    if msg.photo or msg.video or msg.document or msg.animation:
        try: return await msg.edit_caption(caption=text,reply_markup=markup)
        except: pass
    try: return await msg.edit_text(text=text,reply_markup=markup)
    except: pass
    try: await msg.delete()
    except: pass
    try: return await msg.reply_text(text=text,reply_markup=markup)
    except: return None

async def is_user_subscribed(client,uid):
    if uid in OWNER_IDS: return True,None
    chs=settings.get("force_sub_channels",[])
    if not chs: return True,None
    unsub=[]
    for ch in chs:
        try:
            m=await client.get_chat_member(chat_id=ch,user_id=uid)
            if m.status in [ChatMemberStatus.LEFT,ChatMemberStatus.KICKED]: unsub.append(ch)
        except Exception as e:
            if "user_not_participant" in str(e).lower(): unsub.append(ch)
    return (len(unsub)==0),(unsub if unsub else None)

async def send_subscription_prompt(client,uid,cid,pending=None):
    chs=settings.get("force_sub_channels",[]); lang=get_user_language(uid) or "ar"
    if lang == "en":
        text=settings.get("force_sub_message_en") or "⚠️ You must join the channels below before using the bot.\n\nJoin all channels, then press Verify Subscription ✅"
    else:
        text=settings.get("force_sub_message","⚠️ يجب الاشتراك في القنوات أولاً\n\nاشترك ثم اضغط تحقق ✅")
    img=settings.get("force_sub_image"); bc=settings.get("force_sub_buttons",{})
    kb=[]
    for ch in chs:
        kb.append([InlineKeyboardButton(bc.get(ch) or f"📢 اشترك في {ch}", url=f"https://t.me/{ch[1:]}" if ch.startswith("@") else f"https://t.me/c/{str(ch).replace('-100','')}")])
    if pending: user_data[uid]={'pending_action':pending}
    kb.append([InlineKeyboardButton("✅ Verify Subscription" if lang == "en" else "✅ تحقق من الاشتراك",callback_data="check_sub")])
    markup=InlineKeyboardMarkup(kb)
    if img:
        try: await client.send_photo(chat_id=cid,photo=img,caption=text,reply_markup=markup); return
        except: pass
    await client.send_message(chat_id=cid,text=text,reply_markup=markup)

async def check_subscription_and_continue(client,cb,pending=None):
    uid=cb.from_user.id; cid=cb.message.chat.id; msg=cb.message
    is_sub,_=await is_user_subscribed(client,uid)
    if is_sub:
        await cb.answer(translate_ui_text(uid,"تم التحقق!"))
        try: await msg.delete()
        except: pass
        await _try_reward_referral(client,uid)
        if pending:
            at=pending.get('type')
            class FM:
                """Small Bot-API message facade for replaying a pending command."""
                def __init__(s, c, ci, ui, t=""):
                    s.chat = type("C", (), {"id": ci, "type": "private"})()
                    s.from_user = type(
                        "U", (),
                        {"id": ui, "username": None, "first_name": "", "last_name": ""},
                    )()
                    s.text = t
                    s.message_id = 0
                    s.reply_to_message = None

                async def reply_text(s, t, *a, **k):
                    return await client.send_message(s.chat.id, t, *a, **k)
            fm=FM(client,cid,uid,"")
            if at=='search': fm.text=f"/search {pending.get('query','')}"; await search_cmd(client,fm)
            elif at=='check': await check_cmd(client,fm)
            elif at=='start':
                if pending.get('show_intro'):
                    user_data.setdefault(uid, {})["first_start_intro_pending"] = True
                if pending.get('gift_code'): await _process_gift_claim(client, cid, uid, pending['gift_code'])
                if pending.get('show_data'):
                    sd = pending['show_data']
                    await _show_manga_by_deeplink(client, cid, uid, sd['src'], sd['ident'])
                fm.text=""
                await start_cmd(client,fm)
    else:
        await cb.answer(translate_ui_text(uid,"⚠️ اشترك في جميع القنوات أولاً"),show_alert=True)
        await send_subscription_prompt(client,uid,cid,pending)

app=make_legacy_app(BOT_TOKEN)

async def _send_shared_manga_card(client, cid, info, caption, markup):
    """Send the shared manga cover when available, with URL and downloaded-file fallbacks."""
    caption = translate_ui_text(cid, caption)
    cover = _extract_cover_url(info)
    if not cover:
        return await client.send_message(
            cid, caption, reply_markup=markup, parse_mode="HTML"
        )
    cover = urljoin(str(info.get("url") or ""), cover)
    # First let Telegram fetch the image directly; this is fastest for public image URLs.
    try:
        return await client.send_photo(
            chat_id=cid, photo=cover, caption=caption,
            reply_markup=markup, parse_mode="HTML"
        )
    except Exception as direct_error:
        pass
    # Some manga CDNs block Telegram's fetcher. Download with browser-like headers instead.
    try:
        timeout = aiohttp.ClientTimeout(total=25, connect=10)
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36",
            "Referer": str(info.get("url") or ""),
            "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
        }
        async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
            async with session.get(cover, allow_redirects=True) as response:
                if response.status == 200:
                    data = await response.read()
                    content_type = response.headers.get("Content-Type", "").lower()
                    is_image = content_type.startswith("image/") or data.startswith(
                        (b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"GIF87a", b"GIF89a", b"RIFF")
                    )
                    if data and len(data) > 100 and is_image:
                        photo = io.BytesIO(data)
                        photo.name = "manga_cover.jpg"
                        photo.seek(0)
                        return await client.send_photo(
                            chat_id=cid, photo=photo, caption=caption,
                            reply_markup=markup, parse_mode="HTML"
                        )
                else:
                    pass
    except Exception as exc:
        pass
    # Keep the manga usable even if its source has no accessible cover.
    return await client.send_message(
        cid, caption, reply_markup=markup, parse_mode="HTML"
    )

async def _show_manga_by_deeplink(client, cid, uid, src_short, ident):
    src = source_from_code(src_short)
    if not src:
        await client.send_message(cid, translate_ui_text(uid, "⚠️ هذا المصدر لم يعد متاحاً."))
        return
    try:
        api = await asyncio.to_thread(get_source, src)
        manga_url = str(ident)
        info = await asyncio.to_thread(api.get_details, manga_url)
        if not info:
            await client.send_message(cid, translate_ui_text(uid, "❌ تعذر جلب معلومات المانجا.")); return
        chapters = list(reversed(info.get("chapters", [])))
        if not chapters:
            await client.send_message(cid, translate_ui_text(uid, "❌ لا توجد فصول.")); return
        title = clean_manga_title(info.get("name") or info.get("title") or "Manga", manga_url)
        async def pdf(ch, progress=None):
            urls = await api.get_chapter_images_async(ch)
            result = await download_images_parallel(
                urls, client=client, concurrency=2,
                image_progress_callback=progress
            )
            return result
        cover_url = _extract_cover_url(info)
        if cover_url:
            cover_url = urljoin(str(info.get("url") or manga_url), cover_url)
        user_data[uid] = {"chapters": chapters, "title": title, "identifier": info.get("id") or manga_url,
            "page": 0, "source": src, "create_pdf_func": pdf, "manga_url": manga_url,
            "cover_url": cover_url, "genres": info.get("genres", []), "kind": info.get("kind", "")}
        bio = format_manga_bio((info.get("description") or "")[:300])
        cap = f"✦ MANGA VIRUS | مكتبة الأعمال ✦\n\n📖 {html.escape(title)}\n\n{bio}\n\n📚 عدد الفصول: {len(chapters)}"
        user_data[uid]["base_caption"] = cap
        markup,_,_ = create_chapters_markup(chapters, 0, user_data[uid]["identifier"], src, uid)
        await _send_shared_manga_card(client, cid, info, cap, markup)
    except Exception as e:
        await client.send_message(cid, translate_ui_text(uid, f"❌ تعذر فتح المانجا: {str(e)[:180]}"))

async def send_message_with_image(client,cid,text,key,markup=None):
    text = translate_ui_text(cid, text)
    img=settings.get(key)
    if img:
        try: return await client.send_photo(chat_id=cid,photo=img,caption=text, reply_markup=markup)
        except: pass
    return await client.send_message(chat_id=cid,text=text,reply_markup=markup)

def _parse_telegram_post_link(value):
    """Return (chat_id, message_id) for a public or private Telegram post URL."""
    value = str(value or "").strip()
    match = re.fullmatch(
        r"https?://(?:www\.)?(?:t\.me|telegram\.me)/(?:s/)?([A-Za-z0-9_]{5,})/(\d+)/?",
        value, re.IGNORECASE
    )
    if match:
        return "@" + match.group(1), int(match.group(2))
    match = re.fullmatch(
        r"https?://(?:www\.)?(?:t\.me|telegram\.me)/c/(\d+)/(\d+)/?",
        value, re.IGNORECASE
    )
    if match:
        return int("-100" + match.group(1)), int(match.group(2))
    return None

def _custom_post_button_rows(uid):
    """Short one-row shortcuts that copy saved Telegram posts into the user's chat."""
    rows = []
    items = settings.get("custom_post_buttons", [])
    if not isinstance(items, list):
        return rows
    for item in items[:10]:
        if not isinstance(item, dict) or not item.get("id") or not item.get("name"):
            continue
        name = str(item["name"]).strip()
        if not name:
            continue
        rows.append([InlineKeyboardButton(
            f"📌 {name[:22]}",
            callback_data=f"custom_post_{str(item['id'])}",
        )])
    return rows

async def build_main_keyboard(uid):
    lang=get_user_language(uid) or "ar"
    if lang == "en":
        rows = [
            [InlineKeyboardButton("🔍 Explore & Search", callback_data="main_search")],
            [InlineKeyboardButton("🔥 Latest Releases", callback_data="latest_manga_list"), InlineKeyboardButton("⭐ My Library", callback_data="fav_list")],
            [InlineKeyboardButton("👤 My Account", callback_data="my_account"), InlineKeyboardButton("🏷️ Categories", callback_data="main_categories")],
            [InlineKeyboardButton("💬 Help Center", callback_data="help_full"), InlineKeyboardButton("📩 Contact Support", callback_data="complaint_start")],
            *_custom_post_button_rows(uid),
            [InlineKeyboardButton("🌐 Language", callback_data="change_language")],
        ]
        if settings.get("app_message_link"):
            rows.append([InlineKeyboardButton("📲 Manga Virus App", callback_data="send_app_message")])
        if settings.get("tutorial_video_url"):
            rows.append([InlineKeyboardButton("🎬 Quick Guide", url=settings["tutorial_video_url"])])
        rows.append([InlineKeyboardButton("🏆 Top Bot", callback_data="top_menu")])
    else:
        rows = [
            [InlineKeyboardButton("🔍 استكشف وابحث عن مانجا", callback_data="main_search")],
            [InlineKeyboardButton("🔥 أحدث الإصدارات", callback_data="latest_manga_list"), InlineKeyboardButton("⭐ مكتبتي", callback_data="fav_list")],
            [InlineKeyboardButton("👤 حسابي", callback_data="my_account"), InlineKeyboardButton("🏷️ التصنيفات", callback_data="main_categories")],
            [InlineKeyboardButton("💬 مركز المساعدة", callback_data="help_full"), InlineKeyboardButton("📩 تواصل معنا", callback_data="complaint_start")],
            *_custom_post_button_rows(uid),
            [InlineKeyboardButton("🌐 اللغة", callback_data="change_language")],
        ]
        if settings.get("app_message_link"):
            rows.append([InlineKeyboardButton("📲 تطبيق Manga Virus", callback_data="send_app_message")])
        if settings.get("tutorial_video_url"):
            rows.append([InlineKeyboardButton("🎬 دليل الاستخدام", url=settings["tutorial_video_url"])])
        rows.append([InlineKeyboardButton("🏆 توب بوت", callback_data="top_menu")])
    return InlineKeyboardMarkup(rows)

def _account_keyboard(uid=None):
    en = uid is not None and get_user_language(uid) == "en"
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📊 My balance" if en else "📊 رصيدي",callback_data="acc_chapters"), InlineKeyboardButton("🔗 Share" if en else "🔗 مشاركة",callback_data="acc_share")],
        [InlineKeyboardButton("🔄 Refresh" if en else "🔄 تحديث",callback_data="my_account_refresh")],
        [InlineKeyboardButton("❌ Close" if en else "❌ إغلاق",callback_data="close_list")],
    ])

async def _show_my_account(client,msg,uid,edit=False):
    type_line=f"👤 عضو\n📖 فردي: مجاني\n🧩 دمج: {int(get_merge_remaining(uid))}"
    type_line = translate_ui_text(uid, type_line)
    joined=time.strftime("%Y-%m-%d",time.localtime(get_user_joined(uid)))
    try:
        u=await client.get_chat(uid); un=f"@{u.username}" if u.username else "—"
    except: un="—"
    text=translate_ui_text(uid, (f"✦ MANGA VIRUS | حسابي ✦\n\n{type_line}\n\n🆔 المعرّف: {uid}\n📝 اليوزر: {un}\n"
          f"📅 مسجل: {joined}\n⬇️ التحميلات: {get_user_downloads(uid)}"))
    if edit: await safe_edit(msg, text, _account_keyboard(uid))
    else:
        try: await msg.delete()
        except: pass
        await msg.reply_text(text,reply_markup=_account_keyboard(uid))

# Keep strong references to live countdown tasks; asyncio only keeps weak references.
_balance_timer_tasks = set()


def _chapters_balance_content(uid):
    rec=get_daily_usage(uid)
    base=get_user_base(uid); bonus=int(rec.get("bonus",0))
    used=int(rec.get("used",0)); total=base+bonus; rem=max(0,total-used)
    mbase=get_merge_base(uid); mbonus=int(rec.get("merge_bonus",0)); mused=int(rec.get("merge_used",0))
    mtotal=mbase+mbonus; mrem=max(0,mtotal-mused)
    now=time.time()
    merge_note=""; forced_note=""
    if rec.get("merge_reset_at", 0) > now:
        h,m,s=get_time_until_reset(uid, "merge")
        merge_note=f"\n⏰ تجديد: {h:02d}:{m:02d}:{s:02d}"
    if rec.get("reset_expires", 0) > now:
        h,m,s=get_time_until_reset(uid, "forced")
        forced_note=f"\n⚡ تصفير: {h:02d}:{m:02d}:{s:02d}"
    en=get_user_language(uid)=="en"
    if mrem>0:
        balance_note="\n\n✅ حسابك لا يزال فيه رصيد." if not en else "\n\n✅ Your account still has balance."
    else:
        balance_note="\n\n⚠️ رصيد الدمج انتهى." if not en else "\n\n⚠️ Your merge balance is empty."
    balance_text=(
        f"📊 رصيدي\n\n"
        f"📖 التحميل الفردي: مجاني\n\n"
        f"🧩 رصيد الدمج\n"
        f"الإجمالي: {mtotal:,}\n"
        f"المستخدم: {mused:,}\n"
        f"المتبقي: {mrem:,}"
        f"{balance_note}{merge_note}{forced_note}"
    )
    timer_active = mrem<=0 and (
        rec.get("reset_expires",0)>now or rec.get("merge_reset_at",0)>now
    )
    return translate_ui_text(uid,balance_text), timer_active


async def _live_balance_timer(message, uid):
    """Refresh the balance message once per second until its reset countdown ends."""
    while True:
        await asyncio.sleep(1)
        try:
            balance_text, timer_active = _chapters_balance_content(uid)
            if not timer_active:
                await message.edit_text(balance_text, reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("❌ Close" if get_user_language(uid)=="en" else "❌ إغلاق", callback_data="close_list")]
                ]))
                return
            await message.edit_text(balance_text, reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("❌ Close" if get_user_language(uid)=="en" else "❌ إغلاق", callback_data="close_list")]
            ]))
        except Exception as exc:
            # Telegram raises when the message is unchanged or was deleted.
            if "message is not modified" in str(exc).lower():
                continue
            return


def _daily_timer_label(uid):
    h, m, sec = get_time_until_reset(uid, "merge")
    if get_user_language(uid) == "en":
        return f"⏰ Reset in: {h:02d}:{m:02d}:{sec:02d}"
    return f"⏰ التجديد خلال: {h:02d}:{m:02d}:{sec:02d}"


def _daily_timer_keyboard(uid):
    en = get_user_language(uid) == "en"
    rows = []
    rec = get_daily_usage(uid)
    if rec.get("merge_reset_at", 0) > time.time():
        rows.append([InlineKeyboardButton(_daily_timer_label(uid), callback_data="acc_daily_timer_refresh")])
    rows.append([InlineKeyboardButton("❌ Close" if en else "❌ إغلاق", callback_data="close_list")])
    return InlineKeyboardMarkup(rows)


def _daily_timer_text(uid):
    en = get_user_language(uid) == "en"
    label = _daily_timer_label(uid)
    if en:
        return f"⏰ Merge balance reset\n\n{label}"
    return f"⏰ مؤقت تجديد رصيد الدمج\n\n{label}"


async def _live_daily_timer(message, uid):
    """Keep the standalone reset timer text and button synchronized."""
    while True:
        await asyncio.sleep(1)
        try:
            rec = get_daily_usage(uid)
            active = rec.get("merge_reset_at", 0) > time.time()
            await message.edit_text(_daily_timer_text(uid), reply_markup=_daily_timer_keyboard(uid))
            if not active:
                return
        except Exception as exc:
            if "message is not modified" in str(exc).lower():
                continue
            return


async def _show_chapters_balance(client,msg,uid):
    kb=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Close" if get_user_language(uid)=="en" else "❌ إغلاق",callback_data="close_list")]])
    balance_text,timer_active=_chapters_balance_content(uid)
    sent=await msg.reply_text(balance_text,reply_markup=kb)
    if timer_active:
        task=asyncio.create_task(_live_balance_timer(sent,uid))
        _balance_timer_tasks.add(task)
        task.add_done_callback(_balance_timer_tasks.discard)

async def _show_share_link(client,msg,uid):
    link=get_referral_link(uid)
    text=translate_ui_text(uid, (f"🔗 مشاركة البوت\n\n"
          f"🎁 ادعُ أصدقاءك واحصل على مكافأة عن كل صديق ينضم عبر رابطك:\n\n"
          f"🧩 مكافأة دمج الفصول: +{settings.get('referral_bonus_merge',20)}\n\n"
          f"📌 المكافأة مخصصة لدمج الفصول فقط.\n\n"
          f"🔗 رابط الدعوة الخاص بك:\n{link}"))
    kb=InlineKeyboardMarkup([
        [InlineKeyboardButton("📤 Share" if get_user_language(uid)=="en" else "📤 مشاركة",url=f"https://t.me/share/url?url={quote(link)}&text={quote('🎁 Try this bot!' if get_user_language(uid)=='en' else '🎁 جرب هذا البوت!')}")],
        [InlineKeyboardButton("❌ Close" if get_user_language(uid)=="en" else "❌ إغلاق",callback_data="close_list")]])
    await msg.reply_text(text,reply_markup=kb)

async def _show_daily_timer(client,msg,uid):
    en = get_user_language(uid) == "en"
    kb=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Close" if en else "❌ إغلاق",callback_data="close_list")]])
    sent=await msg.reply_text(_daily_timer_text(uid),reply_markup=_daily_timer_keyboard(uid))
    rec=get_daily_usage(uid)
    if rec.get("merge_reset_at",0)>time.time():
        asyncio.create_task(_live_daily_timer(sent,uid))

def create_backup_with_custom_token(tk,bn):
    ts=datetime.now().strftime("%Y%m%d_%H%M%S"); safe=re.sub(r'[^A-Za-z0-9_-]','_',bn)[:30]
    zn=f"bot_{safe}_{ts}.zip"; zp=os.path.join(BACKUP_DIR,zn); tmp_db=zp+".db"
    backup_to(tmp_db)
    cfg={"bot_token":tk,"bot_name":bn,"admins":ADMINS,"owner_ids":OWNER_IDS,"backup_date":ts}
    install='#!/usr/bin/env python3\nimport os, shutil\nBASE=os.path.dirname(os.path.abspath(__file__))\nd=os.path.join(BASE,"data")\nif os.path.isdir(d):\n    for f in os.listdir(d): shutil.copy2(os.path.join(d,f),os.path.join(os.getcwd(),f))\n'
    with zipfile.ZipFile(zp,'w',zipfile.ZIP_DEFLATED) as z:
        z.write(tmp_db, "data/bot.db")
        z.writestr("config/bot_config.json",json.dumps(cfg,ensure_ascii=False,indent=2))
        z.writestr("install.py",install)
    try: os.remove(tmp_db)
    except: pass
    return zp,zn

def restore_from_zip(zp):
    global settings
    try:
        with zipfile.ZipFile(zp,'r') as z:
            if "data/bot.db" not in z.namelist(): return False,[],"❌ ZIP لا يحتوي data/bot.db"
            tmp=tempfile.mktemp(suffix=".db")
            with open(tmp,'wb') as f: f.write(z.read("data/bot.db"))
            ok, err = _validate_db_file(tmp)
            if not ok:
                try: os.remove(tmp)
                except: pass
                return False,[],f"❌ bot.db غير صالح: {err}"
            restore_from(tmp)
            try: os.remove(tmp)
            except: pass
            new_s=load_settings(); settings.clear(); settings.update(new_s); return True,["bot.db"],None
    except Exception as e: return False,[],f"❌ {e}"

def cleanup_old_backups(keep=10):
    try:
        fs=sorted([f for f in os.listdir(BACKUP_DIR) if f.endswith(".zip")], key=lambda x: os.path.getmtime(os.path.join(BACKUP_DIR,x)),reverse=True)
        for o in fs[keep:]: os.remove(os.path.join(BACKUP_DIR,o))
    except: pass

async def send_zip_via_added_bots(manual=False):
    bots=get_all_bots()
    if not bots: return 0,0,"🤖 لا توجد بوتات نسخ مسجلة حالياً.\n\nيمكنك إضافة بوت جديد من زر الإضافة."
    title="يدوية" if manual else "تلقائية"; success=failed=0
    for bid,info in list(bots.items()):
        try:
            token=info.get("token"); target_id=info.get("target_id"); name=info.get("name","?")
            if not token or not target_id: failed+=1; continue
            zp,zn=create_backup_with_custom_token(token,name); sz=os.path.getsize(zp)/1024
            cap=(f"💾 {title} - {name}\n\n📅 {time.strftime('%Y-%m-%d %H:%M')}\n👥 {get_users_count()}\n📥 {get_download_count()}\n📦 {sz:.1f} KB")
            temp_bot=create_bot(token)
            try:
                await temp_bot.send_document(chat_id=target_id,document=as_input_file(zp, filename=zn),caption=cap)
                success+=1
                if not manual: update_bot_last_sent(bid, time.time())
            except Exception:
                failed+=1
            finally:
                try: await temp_bot.session.close()
                except: pass
            try: os.remove(zp)
            except: pass
        except: failed+=1
    cleanup_old_backups(); return success,failed,None

async def auto_backup_task():
    await asyncio.sleep(60)
    while True:
        try:
            bots=get_all_bots()
            if not bots: await asyncio.sleep(3600); continue
            now=time.time(); need=any((now-info.get("last_sent",0))>=BACKUP_INTERVAL for info in bots.values())
            if need: await send_zip_via_added_bots(manual=False)
        except: pass
        await asyncio.sleep(600)

async def latest_manga_refresh_task():
    global latest_manga_cache
    while True:
        try:
            fresh_latest = await asyncio.to_thread(get_all_latest)
            # Keep the last good cache if the API temporarily returns an empty/failed result.
            if fresh_latest:
                latest_manga_cache = fresh_latest
                pass
            else:
                pass
        except Exception as e:
            pass
        await asyncio.sleep(CHECK_INTERVAL)

async def gift_channel_publisher_task():
    await asyncio.sleep(90)
    while True:
        try:
            rows = _conn().execute("SELECT * FROM gift_links WHERE active=1 AND post_enabled=1 AND post_mode='auto' AND channel_id IS NOT NULL").fetchall()
            now = time.time()
            for row in rows:
                link = dict(row); code = link['code']
                if link['expires_at'] <= now:
                    sched = link.get('delete_scheduled_at', 0) or 0
                    if sched > now: continue
                    if link.get('channel_message_id'):
                        await delete_gift_channel_msg(app, link['channel_id'], link['channel_message_id'])
                    _execute("UPDATE gift_links SET channel_message_id=NULL, post_enabled=0, delete_scheduled_at=0 WHERE code=?", (code,))
                    continue
                if link['next_post_at'] <= now:
                    ok, err, new_code = await publish_gift_now(app, link['created_by'], code)
                    if not ok:  pass
        except Exception as e:  pass
        await asyncio.sleep(60)

def get_admin_panel_kb():
    status = "🔓 إيقاف الصيانة" if settings.get("maintenance_mode") else "🔒 وضع الصيانة"
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📊 الإحصائيات والبث",callback_data="sec_broadcast_stats")],
        [InlineKeyboardButton("🎨 تخصيص الواجهة",callback_data="admin_images_section"), InlineKeyboardButton("💬 الرسائل",callback_data="admin_messages_section")],
        [InlineKeyboardButton("📝 الأوصاف",callback_data="admin_captions_section")],
        [InlineKeyboardButton("💾 النسخ الاحتياطي",callback_data="admin_backup_section"), InlineKeyboardButton("🤖 إدارة البوتات",callback_data="admin_bots_section")],
        [InlineKeyboardButton("⚙️ إعدادات التحميل",callback_data="admin_download_settings")],
        [InlineKeyboardButton("🔗 روابط المستخدمين",callback_data="admin_links_section")],
        [InlineKeyboardButton("📌 إدارة أزرار المنشورات",callback_data="admin_post_buttons")],
        [InlineKeyboardButton("👮 إدارة المشرفين",callback_data="admin_manage_admins"), InlineKeyboardButton("🎁 المكافآت",callback_data="admin_rewards_section")],
        [InlineKeyboardButton("🎉 إدارة الهدايا",callback_data="admin_gifts_section"), InlineKeyboardButton("🔗 روابط الهدايا",callback_data="admin_gift_links")],
        [InlineKeyboardButton("♻️ تصفير الأرصدة",callback_data="admin_reset_section")],
        [InlineKeyboardButton("🧩 هدايا الدمج",callback_data="admin_merge_gifts"), InlineKeyboardButton("🧮 عدادات الدمج",callback_data="admin_merge_counters")],
        [InlineKeyboardButton("🚫 الحظر",callback_data="admin_ban_section"), InlineKeyboardButton("📢 الاشتراك الإجباري",callback_data="admin_forcesub_section")],
        [InlineKeyboardButton(status, callback_data="admin_toggle_maintenance")],
        [InlineKeyboardButton("✦ إغلاق لوحة التحكم",callback_data="close_list")]])

# ============ Handlers ============
def build_help_text(uid):
    if get_user_language(uid) == "en":
        help_text = """📘 MANGA VIRUS | COMPLETE HELP CENTER

Welcome to Manga Virus. This guide explains the features available to regular members.

🔎 1. EXPLORE & SEARCH
Use Explore & Search to find manga or manhwa by name.
• Enter the title you want to find.
• Choose one of the available sources.
• Browse the results and select the correct title.
• If nothing appears, try the English, original, or alternate title.
You can also use /search followed by a title, for example: /search Solo Leveling.

🔥 2. LATEST RELEASES
Shows recently updated manga from the available sources.
• Open Latest Releases.
• Select a source.
• Browse the manga and the latest chapter shown for each title.
• Select a title to open its details and chapter list.
This section is useful when you want to discover new updates without searching for a specific title.

🏷️ 3. CATEGORIES
Browse works by genre/category instead of typing a title.
• Open Categories.
• Choose a category.
• Select a manga from the results to view its details and chapters.
The available categories and results depend on the source connected to this section.

📖 4. MANGA DETAILS & CHAPTER LIST
A manga page can show its cover, title, type, genres, story description, number of chapters, and latest chapter.
• The chapter list is arranged in pages.
• Use the navigation controls to move between chapter pages.
• Select the chapter you want, then choose whether to download it as PDF or read it online.
• Some information may be unavailable if the source does not provide it.

📄 5. DOWNLOAD A SINGLE CHAPTER
Single-chapter PDF downloads are free and do not use the merge balance.
1. Open a manga.
2. Find the required chapter.
3. Select it and choose Download PDF.
4. Wait while the bot collects the chapter images and prepares the PDF.
5. Open the PDF document sent in Telegram.
The bot may show image-download and file-upload progress. If a source is temporarily unavailable, try again later.

📖 6. READ ONLINE
You can read a chapter inside Telegram without receiving a PDF file.
1. Open a manga and select a chapter.
2. Choose Read Online.
3. Wait while the reader prepares the pages.
4. Open the reader to view the chapter.
Online reading does not deduct merge credits.

🧩 7. MERGE MULTIPLE CHAPTERS
Merge combines a selected chapter range into one PDF, or lets you read the selected chapters together online.
1. Open a manga and choose the merge option.
2. Enter the chapter range as start-end, for example: 1-10.
3. Check the number of chapters selected.
4. Choose Combined PDF or Read Online.
5. For a PDF, wait until extraction and file preparation finish.
Important:
• Merge uses merge credits; the required balance is based on the number of selected chapters.
• Single-chapter downloads are free; merged PDF chapters consume merge balance.
• The maximum chapters per PDF is limited and shown by the bot when you start a merge.
• If your balance is insufficient, wait for its renewal or use an available merge reward.
• Large ranges take longer to process.
• Online reading of the selected range does not deduct merge credits.

⭐ 8. MY LIBRARY / FAVORITES
Save manga to your personal library so you can return to them later.
• Add a manga using the favorite control on its details page.
• Open My Library to see your saved titles.
• Select a saved title to reopen its details and chapters.
• Remove a title when you no longer want it in your library.
Your library belongs to your Telegram account.

🔔 9. NEW-CHAPTER NOTIFICATIONS
Notifications can alert you when a saved manga has a new chapter.
• Enable or disable notifications from the library.
• Each saved manga can have its own notification setting.
• The overall notification setting can also be switched on or off.
Notifications require the manga to be saved and the source to provide updated chapter information.

👤 10. MY ACCOUNT
The account page displays your Telegram user ID, username when available, registration date, membership type, and recorded downloads.
• My Balance shows your merge-credit total, used amount, and remaining amount.
• Single-chapter PDF downloads are free.
• The merge balance is used for merged PDF chapters.
• The renewal timer is shown when a timed renewal is active.
• Refresh updates the account information shown by the bot.

🔗 11. INVITE FRIENDS & SHARE
The Share section provides your personal invitation link.
• Copy the link and send it to friends.
• An invitation is counted for rewards only after the invited person completes the required subscription step.
• The merge reward amount is displayed in the Share section and may depend on the active bot settings.
You can also share a specific manga from its details page. The special manga link opens that manga directly in the bot for the recipient.

🏆 12. TOP BOT
The leaderboard has three public rankings:
• Top Downloads: ranks members by downloaded chapters. Each chapter inside a merged PDF counts separately.
• Top Participants: ranks members by successful invitations after the invited people complete subscription.
• Top Points: each successful PDF download earns 1 point, and each invited user who completes subscription earns 10 points.
The ranking is based on the bot's recorded activity.

🌐 13. LANGUAGE
Choose Arabic or English from the Language option. Supported menus and messages will use the selected language.

📩 14. CONTACT SUPPORT
Use Contact Support to send a message about a problem or suggestion.
For download problems, include:
• Manga title.
• Source name.
• Chapter number.
• A short description of what happened.
Do not send your Telegram password, login code, or other private security information.

🔐 15. SUBSCRIPTION CHECK
If the bot asks you to join required channels, join all channels shown in the subscription message, then use the verification option. Some bot features remain unavailable until the required subscription is confirmed.

⚠️ GENERAL NOTES
• Manga and chapter availability depends on the external source.
• A source may temporarily fail, change its pages, or stop responding.
• Chapter names, covers, descriptions, and translations are provided by the source and may be incomplete.
• Do not start another download while a previous operation is still running if the bot asks you to wait.
• Use /cancel to cancel a text-entry operation when the bot is waiting for information.

Manga Virus — your manga and manhwa companion."""
    else:
        help_text = """📘 مركز المساعدة | MANGA VIRUS

أهلاً بك في بوت Manga Virus. هذا الدليل يشرح ميزات الاستخدام المتاحة لجميع الأعضاء، وطريقة الاستفادة من كل قسم.

🔎 1. استكشف وابحث عن مانجا
هذا القسم مخصص للعثور على المانجا أو المانهوا بالاسم.
• اضغط «استكشف وابحث عن مانجا».
• اكتب اسم العمل الذي تريد البحث عنه.
• اختر أحد المصادر المتاحة.
• تصفّح النتائج واضغط على العمل الصحيح.
• إذا لم تظهر نتيجة، جرّب الاسم الإنجليزي أو الاسم الأصلي أو اسماً بديلاً.
يمكنك أيضاً استخدام الأمر /search متبوعاً بالاسم، مثال:
 /search Solo Leveling

🔥 2. أحدث الإصدارات
يعرض الأعمال التي حصلت على تحديثات أو فصول حديثة من المصادر المتاحة.
• افتح «أحدث الإصدارات».
• اختر المصدر الذي تريد تصفحه.
• ستظهر قائمة الأعمال مع أحدث فصل متوفر عندما يقدّم المصدر هذه المعلومة.
• اضغط على اسم العمل لفتح التفاصيل وقائمة الفصول.
هذا القسم مناسب لمتابعة الجديد دون الحاجة إلى البحث عن اسم محدد.

🏷️ 3. التصنيفات
يساعدك هذا القسم على اكتشاف الأعمال حسب النوع أو التصنيف بدلاً من كتابة اسم المانجا.
• افتح «التصنيفات».
• اختر التصنيف الذي يناسبك.
• تصفّح الأعمال الظاهرة.
• اضغط على العمل لفتح معلوماته وفصوله.
التصنيفات والنتائج المتاحة تعتمد على المصدر المرتبط بهذا القسم، وقد تختلف عن بقية المصادر.

📖 4. تفاصيل المانجا وقائمة الفصول
عند فتح أي عمل، تظهر صفحة معلوماته وقد تتضمن:
• صورة الغلاف واسم المانجا.
• نوع العمل والتصنيفات.
• نبذة أو وصف القصة.
• عدد الفصول المتوفرة.
• رقم أحدث فصل عند توفره.
تظهر الفصول على صفحات؛ استخدم أزرار التنقل للانتقال بين صفحات القائمة. اختر الفصل المطلوب لتظهر لك طرق فتحه. بعض المعلومات قد لا تظهر إذا كان المصدر لا يوفرها.

📄 5. تحميل فصل واحد بصيغة PDF
تحميل الفصل الواحد مجاني ولا يستهلك رصيد الدمج.
1. افتح صفحة المانجا.
2. ابحث عن الفصل المطلوب في قائمة الفصول.
3. اضغط على الفصل واختر «تحميل PDF».
4. انتظر حتى يجمع البوت صور الفصل ويجهّز ملف PDF.
5. سيصلك ملف PDF داخل محادثة تيليجرام؛ افتحه لقراءة الفصل.
قد يعرض البوت نسبة تقدم استخراج الصور وإرسال الملف. إذا كان المصدر متوقفاً مؤقتاً، حاول مرة أخرى لاحقاً.

📖 6. القراءة المباشرة
تتيح لك قراءة الفصل داخل تيليجرام دون استلام ملف PDF.
1. افتح المانجا واختر الفصل.
2. اختر «قراءة مباشرة».
3. انتظر حتى يتم تجهيز صور الفصل.
4. افتح القارئ لعرض صفحات الفصل.
القراءة المباشرة لا تخصم من رصيد الدمج.

🧩 7. دمج عدة فصول
تستطيع تحديد مجموعة فصول وجمعها في ملف PDF واحد، أو فتحها للقراءة المباشرة ضمن جلسة واحدة.
1. افتح صفحة المانجا واختر الدمج.
2. أرسل نطاق الفصول بهذا الشكل: البداية-النهاية.
3. مثال: 1-10 يعني اختيار الفصول من 1 إلى 10.
4. راجع عدد الفصول التي تم تحديدها.
5. اختر «ملف PDF مدمج» أو «قراءة مباشرة».
6. إذا اخترت PDF، انتظر حتى ينتهي استخراج الصور وتجهيز الملف وإرساله.
معلومات مهمة عن الدمج:
• الدمج يستهلك رصيد الدمج، ويُحسب الرصيد حسب عدد الفصول المحددة.
• تحميل فصل واحد بشكل منفرد مجاني، أما الفصول الموجودة داخل ملف PDF مدمج فتستهلك رصيد الدمج.
• يوجد حد أقصى لعدد الفصول داخل الملف الواحد، ويعرضه البوت عند بدء عملية الدمج.
• إذا لم يكن رصيدك كافياً، انتظر موعد التجديد أو استفد من مكافأة دمج متاحة.
• كلما زاد عدد الفصول زاد وقت المعالجة.
• اختيار القراءة المباشرة للفصول المحددة لا يخصم رصيد الدمج.

⭐ 8. مكتبتي والمفضلة
تسمح لك المكتبة بحفظ الأعمال التي تريد الرجوع إليها لاحقاً.
• أضف المانجا إلى المفضلة من صفحة تفاصيلها.
• افتح «مكتبتي» لمشاهدة الأعمال المحفوظة.
• اضغط على أي عمل محفوظ لفتح تفاصيله وفصوله من جديد.
• يمكنك إزالة العمل من المكتبة عندما لا تحتاج إليه.
المكتبة مرتبطة بحساب تيليجرام الذي استخدمته مع البوت.

🔔 9. تنبيهات الفصول الجديدة
يمكن للبوت تنبيهك عند توفر فصل جديد لعمل محفوظ في مكتبتك.
• فعّل أو أوقف التنبيهات من قسم المكتبة.
• يمكن التحكم بتنبيه كل مانجا بصورة مستقلة.
• يوجد أيضاً إعداد عام لتشغيل التنبيهات أو إيقافها.
حتى تعمل التنبيهات، يجب أن يكون العمل محفوظاً وأن يوفّر مصدره معلومات تحديث الفصول.

👤 10. حسابي
تعرض صفحة الحساب معلوماتك المسجلة لدى البوت، ومنها:
• معرّف تيليجرام الرقمي (ID).
• اسم المستخدم إذا كان متوفراً.
• تاريخ التسجيل.
• نوع العضوية.
• عدد التحميلات المسجلة.
من داخل الحساب ستجد:
• «رصيدي»: يعرض إجمالي رصيد الدمج، والرصيد المستخدم، والمتبقي.
• التحميل الفردي: مجاني.
• رصيد الدمج: مخصص للفصول التي تجمعها في ملف PDF واحد.
• مؤقت التجديد: يظهر عندما يكون هناك موعد تجديد مفعّل.
• «تحديث»: يعيد عرض بيانات الحساب الحالية.

🔗 11. دعوة الأصدقاء ومشاركة الأعمال
قسم «مشاركة» يعرض رابط الدعوة الشخصي الخاص بك.
• انسخ رابطك وأرسله إلى أصدقائك.
• لا تُحتسب الدعوة للمكافأة إلا بعد أن يكمل الشخص المدعو خطوة الاشتراك المطلوبة.
• يعرض القسم مكافأة دمج الفصول المرتبطة بالدعوة، وقد تختلف قيمتها حسب إعدادات البوت الحالية.
ويمكنك أيضاً مشاركة مانجا محددة من صفحة تفاصيلها. رابط مشاركة المانجا يفتح البوت عند المستلم ويعرض العمل المطلوب مباشرة.

🏆 12. توب بوت
يعرض ثلاثة أنواع من الترتيب بين أعضاء البوت:
• توب تحميلات الفصول: يرتّب الأعضاء حسب عدد الفصول التي حمّلوها. كل فصل داخل ملف PDF مدمج يُحسب بشكل مستقل.
• توب المشاركين: يعرض الأعضاء حسب عدد الأشخاص الذين دعوهم وأكملوا الاشتراك المطلوب.
• توب أكثر نقاط: كل تحميل PDF ناجح يمنح نقطة واحدة، وكل شخص تتم دعوته ويكمل الاشتراك يمنح 10 نقاط.
تعتمد النتائج على النشاط الذي سجّله البوت.

🌐 13. اللغة
من خيار «اللغة» تستطيع اختيار العربية أو English. ستظهر القوائم والرسائل المدعومة باللغة التي اخترتها.

📩 14. تواصل معنا
استخدم «تواصل معنا» لإرسال مشكلة أو اقتراح إلى فريق الدعم.
إذا كانت المشكلة متعلقة بالتحميل، اذكر المعلومات التالية:
• اسم المانجا.
• اسم المصدر.
• رقم الفصل.
• شرح مختصر لما حدث أو رسالة الخطأ التي ظهرت.
لا ترسل كلمة مرور تيليجرام أو رمز تسجيل الدخول أو أي معلومات أمنية خاصة.

🔐 15. التحقق من الاشتراك
إذا طلب منك البوت الاشتراك في قنوات محددة، اشترك في جميع القنوات الظاهرة في رسالة الاشتراك، ثم اضغط خيار التحقق. بعض ميزات البوت لن تعمل قبل تأكيد الاشتراك المطلوب.

⚠️ ملاحظات عامة
• توفر المانجا والفصول يعتمد على المصادر الخارجية.
• قد يتوقف أحد المصادر مؤقتاً أو يغيّر طريقة عرض صفحاته.
• الأغلفة والأوصاف وأسماء الفصول يوفرها المصدر، وقد تكون بعض المعلومات ناقصة.
• إذا طلب منك البوت الانتظار بسبب عملية تحميل جارية، انتظر حتى تنتهي قبل بدء عملية أخرى.
• استخدم الأمر /cancel لإلغاء إدخال نصي عندما يكون البوت بانتظار معلومات منك.

Manga Virus — عالمك للمانجا والمانهوا."""
    return help_text


def build_help_pages(uid):
    paragraphs = build_help_text(uid).split("\n\n")
    pages = []
    current = ""
    for paragraph in paragraphs:
        candidate = paragraph if not current else current + "\n\n" + paragraph
        if len(candidate) <= 3200:
            current = candidate
        else:
            if current:
                pages.append(current)
            while len(paragraph) > 3200:
                pages.append(paragraph[:3200])
                paragraph = paragraph[3200:]
            current = paragraph
    if current:
        pages.append(current)
    return pages


def help_page_keyboard(uid, page, total, intro=False):
    en = get_user_language(uid) == "en"
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("⬅️ Previous" if en else "⬅️ السابق", callback_data=("welcome_help_page_" if intro else "help_page_") + str(page - 1)))
    if page < total - 1:
        nav.append(InlineKeyboardButton("Next ➡️" if en else "التالي ➡️", callback_data=("welcome_help_page_" if intro else "help_page_") + str(page + 1)))
    rows = [nav] if nav else []
    if intro:
        rows.append([InlineKeyboardButton("⏭ Skip" if en else "⏭ تخطي", callback_data="welcome_help_skip")])
    else:
        rows.append([InlineKeyboardButton("⬅️ Back" if en else "⬅️ رجوع", callback_data="help_back_home")])
    return InlineKeyboardMarkup(rows)


async def send_welcome_help_page(client, cid, uid, page=0, message=None):
    pages = build_help_pages(uid)
    page = max(0, min(page, len(pages) - 1))
    footer = f"\n\n📄 {page + 1}/{len(pages)}" if get_user_language(uid) == "en" else f"\n\n📄 الصفحة {page + 1} من {len(pages)}"
    markup = help_page_keyboard(uid, page, len(pages), intro=True)
    if message:
        await message.edit_text(pages[page] + footer, reply_markup=markup, disable_web_page_preview=True)
    else:
        await client.send_message(cid, pages[page] + footer, reply_markup=markup, disable_web_page_preview=True)


async def _start_cmd_impl(client,message):
    uid=message.from_user.id
    if settings.get("maintenance_mode", False) and not is_admin_any(uid):
        await message.reply_text(translate_ui_text(uid,"⚠️ البوت في وضع الصيانة\n\nيرجى المحاولة لاحقاً")); return
    if is_banned(uid) and uid not in OWNER_IDS:
        await message.reply_text(translate_ui_text(uid,"🚫 أنت محظور")); return
    is_new=add_user(uid); ref_owner=None; gift_code=None; show_data=None
    if is_new:
        user_data.setdefault(uid, {})["first_start_intro_pending"] = True
    if len(message.text.split())>1:
        pl=message.text.split()[1]
        if pl.startswith("ref_"):
            try:
                oid=int(pl[4:])
                if oid!=uid: ref_owner=oid
            except: pass
        elif pl.startswith("gift_"): gift_code = pl[5:]
        elif pl.startswith("show_"):
            parts = pl[5:].split("_", 1)
            if len(parts) == 2:
                show_data = {'src': parts[0], 'ident': unpack_share_url(parts[1])}
        elif pl.startswith("m_"):
            shared = get_manga_share(pl[2:])
            if shared:
                show_data = {'src': source_code(shared['source']), 'ident': shared['identifier']}
    if is_new and ref_owner and already_referred(uid) is None:
        add_referral(ref_owner,uid); user_data.setdefault(uid,{})["pending_referral_owner"]=ref_owner
    if is_new:
        try:
            un=message.from_user.username or "لا يوجد"
            await client.send_message(OWNER_ID,f"👤 عضو جديد\n\n👤 {message.from_user.first_name or ''}\n🆔 {uid}\n📝 @{un}")
        except: pass
    if not get_user_language(uid):
        user_data.setdefault(uid, {})["pending_language_start"] = message.text or "/start"
        await client.send_message(message.chat.id, language_prompt_text(), reply_markup=language_keyboard())
        return
    is_sub,_=await is_user_subscribed(client,uid)
    if not is_sub:
        pa={'type':'start'}
        if user_data.get(uid, {}).get("first_start_intro_pending"): pa['show_intro'] = True
        if ref_owner: pa['referral_owner']=ref_owner
        if gift_code: pa['gift_code']=gift_code
        if show_data: pa['show_data']=show_data
        await send_subscription_prompt(client,uid,message.chat.id,pa); return
    await _try_reward_referral(client,uid)
    if gift_code: await _process_gift_claim(client, message.chat.id, uid, gift_code)
    if user_data.get(uid, {}).pop("first_start_intro_pending", False):
        await send_welcome_help_page(client, message.chat.id, uid, 0)
        return
    if show_data:
        await _show_manga_by_deeplink(client, message.chat.id, uid, show_data['src'], show_data['ident'])
        return
    kb=await build_main_keyboard(uid); wt=settings.get("welcome_message","🌟 مرحباً!")
    await send_message_with_image(client,message.chat.id,wt,"welcome_image",kb)



@app.on_message(filters.command("start"))
async def start_cmd(client, message):
    try:
        if not message.from_user:
            return
        await _start_cmd_impl(client, message)
    except Exception as exc:
        import traceback
        details = traceback.format_exc()
        pass
        try:
            await message.reply_text(translate_ui_text(uid,"⚠️ حدث خطأ أثناء تشغيل البوت. تم تسجيل الخطأ، حاول مرة أخرى بعد قليل."))
        except Exception as send_exc:
            pass
        try:
            await client.send_message(OWNER_ID, "❌ خطأ في أمر /start:\n" + details[-3000:])
        except Exception:
            pass


async def _try_reward_referral(client,new_uid):
    po=user_data.get(new_uid,{}).get("pending_referral_owner")
    if not po: return
    if not mark_rewarded(po,new_uid): return
    add_merge_bonus(po,settings.get("referral_bonus_merge",20))
    _execute("UPDATE users SET points = points + 10 WHERE uid=?", (int(po),))
    try:
        await client.send_message(po,translate_ui_text(po,f"🎉 مبروك!\n\nحصلت على مكافأة دمج الفصول:\n🧩 +{settings.get('referral_bonus_merge',20)}"))
    except: pass
    user_data.get(new_uid,{}).pop("pending_referral_owner",None)

@app.on_message(filters.command("search"))
async def search_cmd(client,message,query_override=None):
    uid = message.from_user.id
    if query_override is None:
        parts = message.text.split(maxsplit=1)
        query = parts[1].strip() if len(parts) > 1 else ""
    else:
        query = str(query_override).strip()
    if not query:
        await message.reply_text(translate_ui_text(uid, "🔍 اكتب اسم المانجا بعد الأمر، مثال:\n/search Solo Leveling"))
        return
    user_data.setdefault(uid, {})["search_query"] = query
    try:
        sources = await asyncio.to_thread(get_sources, True)
    except Exception as e:
        await message.reply_text(translate_ui_text(uid, f"❌ تعذر الاتصال حالياً. حاول مرة أخرى لاحقاً.")); return
    rows = []
    source_styles = ("primary", "success", "danger")
    for index, source in enumerate(sources):
        sid = str(source["id"]); label = f"📚 {source.get('name') or sid}"[:60]
        # Cycle through Telegram's three supported button colors so adjacent sources differ.
        style = source_styles[index % len(source_styles)]
        rows.append([InlineKeyboardButton(label, callback_data=f"src_{source_code(sid)}", style=style)])
    if not sources:
        await message.reply_text(translate_ui_text(uid, "❌ لا توجد مصادر متاحة حالياً.")); return
    rows.append([InlineKeyboardButton("🌐 Search all sources" if get_user_language(uid)=="en" else "🌐 بحث في جميع المصادر", callback_data="src_all", style="success")])
    rows.append([InlineKeyboardButton("❌ Close" if get_user_language(uid)=="en" else "❌ إغلاق", callback_data="close_list")])
    await send_message_with_image(client, message.chat.id, translate_ui_text(uid, "🔍 اختر المصدر للبحث عن:\n") + query, "sources_image", InlineKeyboardMarkup(rows))

@app.on_message(filters.command("check"))
async def check_cmd(client,message):
    if not is_admin_any(message.from_user.id):
        await message.reply_text(translate_ui_text(uid,"⛔ هذا الأمر للأدمن فقط.")); return
    await message.reply_text(translate_ui_text(uid,"🔄 جاري فحص الفصول الجديدة..."))
    await check_new_chapters()
    await message.reply_text(translate_ui_text(uid,"✅ انتهى فحص المفضلات."))

@app.on_message(filters.command("cancel") & filters.private)
async def cancel_cmd(client,message):
    uid=message.from_user.id
    if user_data.get(uid): user_data.pop(uid,None); await message.reply_text(translate_ui_text(uid, "❌ ملغى"))
    else: await message.reply_text(translate_ui_text(uid, "ℹ️ لا شيء قيد التنفيذ"))

@app.on_message(filters.command("admin") & filters.private)
async def admin_panel(client,message):
    uid=message.from_user.id
    if not is_admin_any(uid): await message.reply_text("⛔ غير مصرح"); return
    if is_added_admin(uid) and not is_main_admin(uid):
        kb=InlineKeyboardMarkup([
            [InlineKeyboardButton("🎁 المكافآت",callback_data="admin_rewards_section")],
            [InlineKeyboardButton("🎁 هدية للجميع",callback_data="admin_gift_all"), InlineKeyboardButton("🎯 لفرد",callback_data="admin_gift_one")],
            [InlineKeyboardButton("❌ إغلاق",callback_data="close_list")]])
        await message.reply_text("🛠️ لوحة الأدمن",reply_markup=kb); return
    await message.reply_text("✦ MANGA VIRUS | CONTROL CENTER ✦\n\nمرحباً بك في مركز إدارة البوت.\nاختر القسم الذي تريد إدارته:", reply_markup=get_admin_panel_kb())

# ============ Unified Callback ============
@app.on_callback_query()
async def unified_callback(client,callback):
    data=callback.data; uid=callback.from_user.id
    cid=callback.message.chat.id; msg=callback.message

    if settings.get("maintenance_mode", False) and not is_admin_any(uid):
        await callback.answer(translate_ui_text(uid,"⚠️ صيانة"), show_alert=True); return
    if data=="check_sub":
        await check_subscription_and_continue(client,callback,user_data.get(uid,{}).get('pending_action')); return
    if data=="change_language":
        await callback.answer()
        await msg.reply_text(language_prompt_text(), reply_markup=language_keyboard())
        return
    if data in ("language_ar", "language_en"):
        selected = set_user_language(uid, "en" if data == "language_en" else "ar")
        await callback.answer("Language saved" if selected == "en" else "تم حفظ اللغة")
        pending_start = user_data.get(uid, {}).pop("pending_language_start", None)
        try: await msg.delete()
        except: pass
        if pending_start is not None:
            class LanguageStartMessage:
                def __init__(self):
                    self.from_user = callback.from_user
                    self.chat = callback.message.chat
                    self.text = pending_start
                async def reply_text(self, text, *args, **kwargs):
                    return await client.send_message(self.chat.id, text, *args, **kwargs)
            await _start_cmd_impl(client, LanguageStartMessage())
        else:
            if selected == "en":
                welcome = "🖤 Welcome to Manga Virus 🦠\nYour gateway to the world of manga and manhwa!"
            else:
                welcome = settings.get("welcome_message", "🌟 مرحباً!")
            await client.send_message(cid, welcome, reply_markup=await build_main_keyboard(uid))
        return
    if is_banned(uid) and uid not in OWNER_IDS: await callback.answer("🚫",show_alert=True); return
    if data == "send_app_message":
        await callback.answer()
        post = _parse_telegram_post_link(settings.get("app_message_link"))
        if not post:
            await msg.reply_text(translate_ui_text(uid,"⚠️ رابط تطبيق البوت غير مضبوط حالياً."))
            return
        try:
            await client.copy_message(
                chat_id=cid,
                from_chat_id=post[0],
                message_id=post[1],
            )
        except Exception:
            await msg.reply_text(
                "⚠️ تعذر إرسال منشور التطبيق. تأكد أن البوت يستطيع الوصول إلى القناة أو المجموعة التي تحتوي الرابط."
            )
        return
    if data!="check_sub":
        is_sub,_=await is_user_subscribed(client,uid)
        if not is_sub:
            await callback.answer(translate_ui_text(uid,"⚠️ اشترك أولاً"),show_alert=True); await send_subscription_prompt(client,uid,cid); return
    if data.startswith("custom_post_"):
        post_id = data[len("custom_post_"):]
        items = settings.get("custom_post_buttons", [])
        item = next(
            (entry for entry in items if isinstance(entry, dict) and str(entry.get("id")) == post_id),
            None,
        ) if isinstance(items, list) else None
        if not item:
            await callback.answer("⚠️ الزر غير متاح", show_alert=True)
            return
        post = _parse_telegram_post_link(item.get("link"))
        if not post:
            await callback.answer("⚠️ رابط المنشور غير صالح", show_alert=True)
            return
        await callback.answer("⏳ جاري إرسال المنشور")
        try:
            # copy_message copies the original media/caption without forwarding attribution.
            await client.copy_message(
                chat_id=cid,
                from_chat_id=post[0],
                message_id=post[1],
            )
        except Exception:
            await client.send_message(
                cid,
                "⚠️ تعذر نسخ المنشور. تأكد أن البوت يستطيع الوصول إلى القناة والمنشور، "
                "وأن حماية المحتوى لا تمنع النسخ.",
            )
        return
    if data == "top_menu":
        await msg.edit_text(
            "🏆 توب بوت\n\nاختر التصنيف الذي تريد عرضه:" if get_user_language(uid) != "en"
            else "🏆 Top Bot\n\nChoose a leaderboard:",
            reply_markup=build_top_keyboard(uid),
        )
        await callback.answer()
        return
    if data == "top_menu_back":
        await msg.edit_text(
            "🏆 توب بوت\n\nاختر التصنيف الذي تريد عرضه:" if get_user_language(uid) != "en"
            else "🏆 Top Bot\n\nChoose a leaderboard:",
            reply_markup=build_top_keyboard(uid),
        )
        await callback.answer()
        return
    if data in ("top_downloads", "top_participants", "top_points"):
        await msg.edit_text(build_top_text(uid, data), reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("⬅️ رجوع" if get_user_language(uid) != "en" else "⬅️ Back", callback_data="top_menu_back")],
            [InlineKeyboardButton("🏠 الرئيسية" if get_user_language(uid) != "en" else "🏠 Home", callback_data="top_home")],
        ]))
        await callback.answer()
        return
    if data == "top_home":
        welcome = "🖤 Welcome to Manga Virus 🦠" if get_user_language(uid) == "en" else settings.get("welcome_message", "🌟 مرحباً!")
        await msg.edit_text(welcome, reply_markup=await build_main_keyboard(uid))
        await callback.answer()
        return
    if data=="close_list":
        try: await msg.delete()
        except: pass
        await callback.answer("✅"); return

    if data.startswith("complaint_reply_"):
        if not is_admin_any(uid):
            await callback.answer("⛔ غير مصرح", show_alert=True); return
        try:
            target_uid = int(data.rsplit("_", 1)[1])
        except (TypeError, ValueError):
            await callback.answer("⚠️ مستخدم غير صالح", show_alert=True); return
        user_data[uid] = {"awaiting_complaint_reply": target_uid}
        await msg.reply_text(
            f"✍️ اكتب ردك للمستخدم {target_uid}.\nسيتم إرساله إليه مباشرة.\n\nللإلغاء أرسل /cancel"
        )
        await callback.answer("✍️ اكتب الرد")
        return

    if data=="complaint_start":
        await callback.answer("📩"); user_data[uid]={"awaiting_complaint":True}
        await msg.reply_text(translate_ui_text(uid,"📩 شكوى\n\n✍️ اكتب:"), reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel" if get_user_language(uid)=="en" else "❌ إلغاء",callback_data="cancel_complaint")]])); return
    if data=="cancel_complaint":
        user_data.pop(uid,None)
        try: await msg.delete()
        except: pass
        await callback.answer("❌"); return
    if data == "welcome_help_skip":
        await callback.answer()
        try: await msg.delete()
        except: pass
        welcome = "🖤 Welcome to Manga Virus 🦠" if get_user_language(uid) == "en" else settings.get("welcome_message", "🌟 مرحباً!")
        await client.send_message(cid, welcome, reply_markup=await build_main_keyboard(uid))
        return
    if data == "help_back_home":
        await callback.answer()
        welcome = "🖤 Welcome to Manga Virus 🦠" if get_user_language(uid) == "en" else settings.get("welcome_message", "🌟 مرحباً!")
        await msg.edit_text(welcome, reply_markup=await build_main_keyboard(uid))
        return
    if data in ("help_full", "help", "help_home", "welcome_help") or data.startswith(("help_topic_", "help_page_", "welcome_help_page_")):
        await callback.answer()
        intro = data == "welcome_help" or data.startswith("welcome_help_page_")
        pages = build_help_pages(uid)
        page = 0
        prefix = "welcome_help_page_" if intro else "help_page_"
        if data.startswith(prefix):
            try:
                page = int(data[len(prefix):])
            except (TypeError, ValueError):
                page = 0
        page = max(0, min(page, len(pages) - 1))
        footer = f"\n\n📄 {page + 1}/{len(pages)}" if get_user_language(uid) == "en" else f"\n\n📄 الصفحة {page + 1} من {len(pages)}"
        keyboard = help_page_keyboard(uid, page, len(pages), intro=intro)

        try:
            await msg.edit_text(pages[page] + footer, reply_markup=keyboard, disable_web_page_preview=True)
        except Exception as exc:
            # On the first open, if the menu message cannot be edited, send the first page.
            if data in ("help_full", "help", "help_home", "welcome_help"):
                await msg.reply_text(pages[page] + footer, reply_markup=keyboard, disable_web_page_preview=True)
            else:
                raise
        return
    if data=="main_search":
        await callback.answer("🔍")
        user_data.setdefault(uid, {})["awaiting_search_query"] = True
        await msg.reply_text(
            translate_ui_text(uid, "🔎 أرسل اسم المانجا أو المانهوا التي تريد البحث عنها.\n\nمثال: Solo Leveling\n\nللإلغاء أرسل /cancel"),
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Close" if get_user_language(uid)=="en" else "❌ إغلاق",callback_data="close_list")]])
        )
        return
    if data=="my_account": await callback.answer("👤"); await _show_my_account(client,msg,uid,edit=False); return
    if data=="my_account_refresh": await callback.answer("🔄"); await _show_my_account(client,msg,uid,edit=True); return
    if data=="acc_chapters": await callback.answer("📊"); await _show_chapters_balance(client,msg,uid); return
    if data=="acc_share": await callback.answer("🔗"); await _show_share_link(client,msg,uid); return
    if data=="acc_daily_timer_refresh":
        await callback.answer("🔄")
        try:
            await msg.edit_text(_daily_timer_text(uid), reply_markup=_daily_timer_keyboard(uid))
        except Exception:
            pass
        return
    if data=="acc_daily_timer": await callback.answer("⏰"); await _show_daily_timer(client,msg,uid); return
    if data=="share_referral": await callback.answer("🔗"); await _show_share_link(client,msg,uid); return

    if data=="fav_list":
        m,s,c=create_fav_list_markup(uid)
        try: await msg.delete()
        except: pass
        await send_message_with_image(client,cid,_favorites_caption(uid,c),"favorites_image",m)
        await callback.answer("⭐"); return

    if data=="toggle_notifications":
        cur=is_notifications_enabled(uid); set_notifications_enabled(uid,not cur)
        m,s,c=create_fav_list_markup(uid)
        caption=_favorites_caption(uid,c)
        try:
            await msg.edit_caption(caption=caption,reply_markup=m)
        except Exception:
            try: await msg.edit_text(caption,reply_markup=m)
            except: pass
        await callback.answer("✅" if not cur else "❌"); return

    if data=="latest_manga_list":
        await callback.answer("📚")
        try:
            sources = await asyncio.to_thread(get_sources, True)
        except Exception as e:
            sources = []
        if not sources:
            await safe_edit(msg,translate_ui_text(uid,"❌ تعذر تحميل قائمة المصادر"))
            return
        kb=[]
        source_styles = ("primary", "success", "danger")
        for index, source in enumerate(sources):
            sid=str(source.get("id") or "")
            if not sid: continue
            name=str(source.get("name") or sid)
            # Give each source its own position-based color; colors repeat after three.
            style = source_styles[index % len(source_styles)]
            kb.append([InlineKeyboardButton("📚 " + name[:45],callback_data=f"latest_src_{source_code(sid)}",style=style)])
        kb.append([InlineKeyboardButton("🏠 Main menu" if get_user_language(uid)=="en" else "🏠 القائمة الرئيسية",callback_data="latest_home")])
        try: await msg.delete()
        except: pass
        await send_message_with_image(client,cid,translate_ui_text(uid,"📚 اختر مصدر أحدث الفصول:"),"sources_image",InlineKeyboardMarkup(kb)); return

    if data.startswith("latest_src_"):
        await callback.answer("⏳")
        src=source_from_code(data[len("latest_src_"):])
        global latest_manga_cache
        try:
            if not latest_manga_cache:
                latest_manga_cache = await asyncio.to_thread(get_all_latest)
            selected=[(i,item) for i,item in enumerate(latest_manga_cache)
                      if len(item)>4 and str(item[4])==src]
            if not selected:
                fresh = await asyncio.to_thread(get_source(src).get_latest_updates)
                refreshed=[]
                for item in fresh[:LATEST_PER_SOURCE]:
                    title=str(item.get("title") or item.get("name") or "Manga")
                    url=item.get("url") or item.get("manga_url") or item.get("link")
                    if not url: continue
                    ident=str(item.get("id") or url)
                    chapter=str(item.get("latest_chapter") or item.get("last_chapter") or item.get("chapter") or "")
                    refreshed.append((title,str(url),ident,chapter,src))
                latest_manga_cache=[x for x in latest_manga_cache if len(x)<=4 or str(x[4])!=src]+refreshed
                selected=[(i,item) for i,item in enumerate(latest_manga_cache)
                          if len(item)>4 and str(item[4])==src]
        except Exception as e:
            pass
            await safe_edit_fresh_text(client,msg,cid,"❌ تعذر تحميل أحدث الفصول من هذا المصدر")
            return
        if not selected:
            await safe_edit_fresh_text(client,msg,cid,"❌ لا توجد مانجا حديثة في هذا المصدر",
                InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Sources" if get_user_language(uid)=="en" else "⬅️ المصادر",callback_data="latest_manga_list",style="danger")],
                                      [InlineKeyboardButton("🏠 Main menu" if get_user_language(uid)=="en" else "🏠 القائمة الرئيسية",callback_data="latest_home")]]))
            return
        kb=[]
        for i,item in selected:
            title,url,ident=item[:3]
            chapter=item[3] if len(item)>3 else ""
            label=f"📖 {str(title)[:32]}" + (f" — {str(chapter)[:12]}" if chapter else "")
            kb.append([InlineKeyboardButton(label,callback_data=f"latest_{i}")])
        kb.append([InlineKeyboardButton("⬅️ Sources" if get_user_language(uid)=="en" else "⬅️ المصادر",callback_data="latest_manga_list",style="danger")])
        kb.append([InlineKeyboardButton("🏠 Main menu" if get_user_language(uid)=="en" else "🏠 القائمة الرئيسية",callback_data="latest_home")])
        try: await msg.delete()
        except: pass
        await send_message_with_image(client,cid,translate_ui_text(uid,"🔥 أحدث الفصول في المصدر المحدد:"),"results_image",InlineKeyboardMarkup(kb)); return

    if data=="latest_home":
        await callback.answer("🏠")
        welcome=settings.get("welcome_message","🌟 مرحباً بك في بوت المانجا")
        # A manga details message is a photo; editing its caption leaves the old cover visible.
        # Delete that media message and send the main menu as a clean text message instead.
        try:
            await msg.delete()
        except Exception:
            pass
        await client.send_message(
            chat_id=cid,
            text=welcome,
            reply_markup=await build_main_keyboard(uid)
        )
        return

    if data=="main_categories" or data.startswith("cat_pg_"):
        page=0 if data=="main_categories" else int(data.replace("cat_pg_",""))
        await callback.answer("⏳")
        genres=await asyncio.to_thread(get_source("mangalik").get_genres)
        if not genres: await safe_edit(msg,"❌"); return
        per=12; tp=math.ceil(len(genres)/per); cur=genres[page*per:(page+1)*per]; kb,row=[],[]
        for i,(n,s) in enumerate(cur):
            row.append(InlineKeyboardButton(f"{n}",callback_data=f"cat_g_{page*per+i}"))
            if len(row)==2: kb.append(row); row=[]
        if row: kb.append(row)
        nav=[]
        if page>0: nav.append(InlineKeyboardButton("⬅️",callback_data=f"cat_pg_{page-1}"))
        if page<tp-1: nav.append(InlineKeyboardButton("➡️",callback_data=f"cat_pg_{page+1}"))
        if nav: kb.append(nav)
        kb.append([InlineKeyboardButton("❌ Close" if get_user_language(uid)=="en" else "❌ إغلاق",callback_data="close_list")])
        await safe_edit(msg,f"🏷️ التصنيفات ({page+1}/{tp})",InlineKeyboardMarkup(kb)); return

    if data.startswith("cat_g_"):
        idx=int(data[6:]); genres=await asyncio.to_thread(get_source("mangalik").get_genres)
        if not genres or idx>=len(genres): await callback.answer("⚠️",show_alert=True); return
        slug,name=genres[idx][1],genres[idx][0]; await callback.answer("⏳")
        await safe_edit(msg,f"⏳ {name}")
        mangas=await asyncio.to_thread(get_source("mangalik").get_manga_by_genre, slug, 1)
        if not mangas: await safe_edit(msg,"❌",InlineKeyboardMarkup([[InlineKeyboardButton("🔙",callback_data=f"cat_pg_{idx//12}"), InlineKeyboardButton("❌",callback_data="close_list")]])); return
        kb=[[InlineKeyboardButton(f"📖 {item.get('title','Manga')[:40]}",callback_data=f"cat_sel_{idx}_{i}")] for i,item in enumerate(mangas)]
        kb.append([InlineKeyboardButton("🔙 Back" if get_user_language(uid)=="en" else "🔙 رجوع",callback_data=f"cat_pg_{idx//12}"), InlineKeyboardButton("❌ Close" if get_user_language(uid)=="en" else "❌ إغلاق",callback_data="close_list")])
        await safe_edit(msg,f"🏷️ {name} ({len(mangas)})",InlineKeyboardMarkup(kb)); return

    if data.startswith("cat_sel_"):
        p=data.split("_"); idx=int(p[2]); i=int(p[3])
        genres=await asyncio.to_thread(get_source("mangalik").get_genres)
        if not genres or idx>=len(genres): return
        mangas=await asyncio.to_thread(get_source("mangalik").get_manga_by_genre, genres[idx][1], 1)
        if i>=len(mangas): return
        user_data.setdefault(uid,{})["search_results"]=[mangas[i]]
        user_data[uid]["source"]="mangalik"
        data="sel_mangalik_0"

    if data.startswith("sel_") or data.startswith("fav_open_") or data.startswith("latest_"):
        manga_url = None
        if data.startswith("sel_"):
            _, src_token, idx = data.split("_", 2); idx=int(idx)
            src = source_from_code(src_token) or src_token
            results=user_data.get(uid,{}).get("search_results",[])
            if idx>=len(results): return
            item=results[idx]
            manga_url=item.get("url") or item.get("manga_url")
            ident=str(item.get("id") or manga_url or "")
        elif data.startswith("fav_open_"):
            idx=int(data.split("_")[2]); favs=get_favorites(uid)
            if idx>=len(favs): return
            item=favs[idx]; src=str(item["source"]); ident=str(item["identifier"])
            manga_url=item.get("manga_url") or (ident if ident.startswith("http") else None)
        else:
            idx=int(data.split("_")[1])
            if idx>=len(latest_manga_cache): return
            item=latest_manga_cache[idx]
            src=str(item[4]) if len(item)>4 else "mangalik"
            manga_url=item[1]
            ident=str(item[2] or manga_url)
            user_data.setdefault(uid,{})["search_results"]=[{"title":item[0],"url":manga_url,"id":ident}]
        if not manga_url:
            await callback.answer(translate_ui_text(uid,"رابط المانجا غير متوفر"),show_alert=True); return
        await callback.answer("⏳"); await safe_edit(msg,translate_ui_text(uid,"⏳ جاري تحميل معلومات المانجا..."))
        try:
            api=await asyncio.to_thread(get_source,src)
            info=await asyncio.to_thread(api.get_details,manga_url)
            if not info: await safe_edit(msg,"❌ تعذر جلب المعلومات"); return
            chs=list(reversed(info.get("chapters",[])))
            if not chs: await safe_edit(msg,"❌ لا توجد فصول"); return
            title=clean_manga_title(info.get("name") or info.get("title") or ident,ident)
            description=(info.get("description") or "")[:300]
            cover=info.get("cover_url")
            genres=info.get("genres") or []
            kind=info.get("kind") or ""
            async def pdf(ch,_api=api,_client=client,progress=None):
                image_urls=await _api.get_chapter_images_async(ch)
                result = await download_images_parallel(
                    image_urls, client=_client, concurrency=2,
                    image_progress_callback=progress
                )
                return result
            user_data[uid]={"chapters":chs,"title":title,"identifier":ident,"page":0,"source":src,
                "create_pdf_func":pdf,"manga_url":manga_url,"cover_url":cover,"genres":genres,"kind":kind,
                "latest_mode":data.startswith("latest_"),"latest_source_id":src}
            parts=[f"{title}"]
            if kind: parts.append(f"📚 {kind}")
            if genres: parts.append("🏷️ " + " | ".join(map(str,genres[:8])))
            if description: parts.extend(["",format_manga_bio(description)])
            parts.extend(["",f"📖 {len(chs)} فصل"])
            if chs:
                latest=chs[-1]
                label=latest.get("number") or latest.get("num_str") or latest.get("chapter_number") or ""
                if not label:
                    candidate=str(latest.get("title") or "").strip()
                    # Never show relative publication time as the chapter number.
                    time_label=re.search(
                        r"\b(?:ago|hour|hours|minute|minutes|day|days|week|weeks|month|months|year|years)\b|"
                        r"(?:منذ|ساعة|ساعات|دقيقة|دقائق|يوم|أيام|اسبوع|أسبوع|شهر|سنة)",
                        candidate, re.IGNORECASE
                    )
                    match=re.search(r"(?:chapter|ch\.?|فصل)\s*#?\s*(\d+(?:\.\d+)?)", candidate, re.IGNORECASE)
                    if match and not time_label:
                        label=match.group(1)
                if label: parts.append(f"📌 آخر فصل: {label}")
            cap="\n".join(parts); user_data[uid]["base_caption"]=cap
            markup,_,_=create_chapters_markup(chs,0,ident,src,uid)
            try: await msg.delete()
            except: pass
            await send_cover_message(msg,cover,cap,markup,referer=api.BASE)
        except Exception as e:
            pass
            await safe_edit(msg,f"❌ {str(e)[:180]}")
        return

    if data.startswith("share_manga_"):
        src_short = data.replace("share_manga_", "")
        info = user_data.get(uid, {})
        ident = info.get("manga_url") or info.get("identifier")
        title = info.get('title', 'مانجا')
        if not ident:
            await callback.answer(translate_ui_text(uid,"⚠️ لا توجد بيانات، افتح المانجا أولاً"), show_alert=True)
            return
        source_id = source_from_code(src_short)
        if not source_id:
            await callback.answer(translate_ui_text(uid,"⚠️ مصدر المانجا غير متاح"), show_alert=True)
            return
        share_code = create_manga_share_code(source_id, ident)
        share_url = f"https://t.me/{BOT_USERNAME}?start=m_{share_code}"
        txt = (
            f"🔗 رابط مشاركة المانجا\n\n"
            f"📚 {title}\n\n"
            f"{share_url}\n\n"
            f"💡 انسخ الرابط وشاركه مع أصدقائك\n"
            f"✨ عند فتحه يفتح البوت ويعرض المانجا تلقائياً"
        )
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("❌ Close" if get_user_language(uid)=="en" else "❌ إغلاق", callback_data="close_list")]
        ])
        await msg.reply_text(translate_ui_text(uid, txt), reply_markup=kb)
        await callback.answer(translate_ui_text(uid, "🔗 الرابط جاهز — انسخه"))
        return

    if data.startswith(("pg_","f_","l_")):
        try:
            if data.startswith("pg_"): p=data.split("_"); src_short,pg=p[1],int(p[2])
            elif data.startswith("f_"): p=data.split("_"); src_short=p[1]; pg=0
            else:
                p=data.split("_"); src_short=p[1]
                chs=user_data.get(uid,{}).get('chapters',[]); pg=max(0,math.ceil(len(chs)/10)-1)
        except: return
        src = source_from_code(src_short)
        if not src or uid not in user_data: await callback.answer("⚠️"); return
        chs=user_data[uid].get('chapters',[]); ident=user_data[uid].get('identifier')
        if not chs: return
        user_data[uid]['page']=pg; m,p2,tot=create_chapters_markup(chs,pg,ident,src,uid)
        base=user_data[uid].get('base_caption'); txt=(base+f"\n\n📄 {p2+1}/{tot}") if base else f"📄 {p2+1}/{tot}"
        try:
            await msg.edit_caption(caption=txt, reply_markup=m, parse_mode="html")
        except Exception:
            # If Telegram rejects the caption edit (for example due to formatting
            # or caption length), recreate the manga card so the synopsis/quote
            # and cover are not lost when moving to another chapter-list page.
            try:
                await send_cover_message(msg, user_data[uid].get("cover_url"), txt, m)
                await msg.delete()
            except Exception:
                pass
        await callback.answer(f"{p2+1}"); return

    if data.startswith("rf_"):
        src_short=data.split("_")[1]; src=source_from_code(src_short)
        if not src: return
        ident=user_data.get(uid, {}).get('identifier')
        if not ident: await callback.answer("⚠️"); return
        await callback.answer("🔄"); await safe_edit(msg,"⏳")
        try:
            murl_k=user_data.get(uid,{}).get("manga_url")
            if not murl_k: await safe_edit(msg,"⚠️ رابط المانجا غير موجود"); return
            api=await asyncio.to_thread(get_source,src)
            info=await asyncio.to_thread(api.get_details,murl_k)
            if not info: await safe_edit(msg,"❌"); return
            chs=list(reversed(info.get("chapters",[])))
            if not chs: await safe_edit(msg,"❌ لا فصول"); return
            t=clean_manga_title(info.get("name") or info.get("title") or ident,ident)
            d=(info.get("description") or "")[:300]
            cover=info.get("cover_url")
            async def pdf(ch,_api=api,_c=client,progress=None):
                urls=await _api.get_chapter_images_async(ch)
                result = await download_images_parallel(
                    urls, client=_c, concurrency=2,
                    image_progress_callback=progress
                )
                return result
            ref=api.BASE
        except Exception as e: await safe_edit(msg,f"❌ {e}"); return
        if not chs: await safe_edit(msg,"❌"); return
        user_data[uid]={'chapters':chs,'title':t,'identifier':ident,'page':0,'source':src,'create_pdf_func':pdf,'manga_url':murl_k,'cover_url':cover}
        bio=format_manga_bio(d)
        cap=f"{t} (محدث) 🔄\n{bio}\n📚 {len(chs)} فصل"
        user_data[uid]['base_caption']=cap
        m,_,_=create_chapters_markup(chs,0,ident,src,uid)
        try: await msg.delete()
        except: pass
        await send_cover_message(msg,cover,cap,m,referer=ref); return

    if data.startswith("pdfnav_prev_") or data.startswith("pdfnav_next_"):
        p = data.split("_")
        if len(p) != 4:
            await callback.answer("⚠️", show_alert=True); return
        data = "ch_" + p[2] + "_" + p[3]

    if data.startswith("pdfnav_back_"):
        code = data.rsplit("_", 1)[-1]
        source = source_from_code(code)
        info = user_data.get(uid, {})
        chapters = info.get("chapters", [])
        if not source or not chapters:
            await callback.answer("انتهت صلاحية القائمة، افتح المانجا مجدداً.", show_alert=True); return
        markup, page, total_pages = create_chapters_markup(chapters, info.get("page", 0), info.get("identifier"), source, uid)
        caption = info.get("base_caption") or str(info.get("title") or "قائمة الفصول")
        caption += "\n\n📄 " + str(page + 1) + "/" + str(total_pages)
        try:
            await send_cover_message(msg, info.get("cover_url"), caption, markup)
            try:
                await msg.delete()
            except Exception:
                pass
        except Exception:
            await msg.reply_text(caption, reply_markup=markup, parse_mode="html")
        await callback.answer("📚 تم الرجوع إلى الغلاف")
        return

    if data.startswith("pdfmerge_range_") or data.startswith("pdfmerge_next_"):
        code = data.rsplit("_", 1)[-1]
        source = source_from_code(code)
        info = user_data.get(uid, {})
        chapters = info.get("chapters", [])
        merge_context = info.get("pdf_merge_context") or {}
        if not source or not chapters or merge_context.get("source") != source:
            await callback.answer("انتهت صلاحية بيانات الدمج.", show_alert=True); return
        if data.startswith("pdfmerge_next_"):
            selected_end = int(merge_context.get("last_index", -1))
            next_batch = chapters[selected_end + 1:selected_end + 11]
            if not next_batch:
                await callback.answer("لا توجد فصول تالية للدمج.", show_alert=True); return

            def _pdf_ch_num(ch):
                raw = str(ch.get("number") or ch.get("num_str") or ch.get("display_text") or ch.get("title") or "")
                match = re.search(r"(\d+(?:\.\d+)?)", raw)
                return float(match.group(1)) if match else None

            nums = [_pdf_ch_num(ch) for ch in next_batch]
            nums = [n for n in nums if n is not None]
            if len(nums) != len(next_batch):
                await callback.answer("تعذر تحديد أرقام الفصول التالية.", show_alert=True); return

            start_num, end_num = min(nums), max(nums)
            user_data[uid]["awaiting_merge_range"] = {
                "src": source,
                "ident": info.get("identifier"),
                "chapters": chapters,
                "selected_chapters": next_batch,
            }
            # Reuse the normal merge pipeline, but supply the exact next ten chapters
            # so no manual range message or confirmation is required.
            await callback.answer("⏳ بدأ دمج الفصول التالية مباشرة")
            # The legacy app exposes aiogram-compatible messages; they do not
            # implement Pydantic's model_copy(). Build only the fields used by
            # handle_all_text and delegate replies to the original callback message.
            synthetic_message = SimpleNamespace(
                from_user=callback.from_user,
                text=f"{start_num:g}-{end_num:g}",
                chat=msg.chat,
                reply_text=msg.reply_text,
            )
            try:
                await handle_all_text(client, synthetic_message)
            except Exception as exc:
                user_data[uid].pop("awaiting_merge_range", None)
                print(
                    f"[Merge next 10] FAILED user={uid} source={source}: "
                    f"{type(exc).__name__}: {exc}",
                    flush=True,
                )
                await msg.reply_text("❌ تعذر بدء دمج الفصول التالية. حاول مرة أخرى.")
            return

        user_data[uid]["awaiting_merge_range"] = {
            "src": source, "ident": info.get("identifier"), "chapters": chapters
        }
        await msg.reply_text("🔴 أرسل نطاق الفصول الجديد بهذا الشكل: البداية-النهاية\nمثال: 31-40")
        await callback.answer("تم فتح إعدادات الدمج")
        return

    if data.startswith("ch_"):
        p = data.split("_")
        if len(p) != 3:
            await callback.answer("⚠️", show_alert=True); return
        src = source_from_code(p[1])
        try:
            idx = int(p[2])
        except ValueError:
            await callback.answer("⚠️", show_alert=True); return
        info = user_data.get(uid, {})
        chapters = info.get("chapters", [])
        if not src or idx < 0 or idx >= len(chapters):
            await callback.answer("انتهت صلاحية الفصل.", show_alert=True); return
        en = get_user_language(uid) == "en"
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("🔵 📄 Download PDF" if en else "🔵 📄 تحميل PDF", callback_data=f"chpdf_{p[1]}_{idx}")],
            [InlineKeyboardButton("🟢 📖 Read online" if en else "🟢 📖 قراءة مباشرة", callback_data=f"chread_{p[1]}_{idx}")],
        ])
        await msg.reply_text("Choose how to open this chapter:" if en else "اختَر طريقة فتح الفصل:", reply_markup=kb)
        await callback.answer()
        return

    if data.startswith("chread_"):
        p = data.split("_")
        if len(p) != 3:
            await callback.answer("⚠️", show_alert=True); return
        src = source_from_code(p[1])
        try:
            idx = int(p[2])
        except ValueError:
            await callback.answer("⚠️", show_alert=True); return
        info = user_data.get(uid, {})
        chapters = info.get("chapters", [])
        if not src or idx < 0 or idx >= len(chapters):
            await callback.answer("انتهت صلاحية الفصل.", show_alert=True); return
        await callback.answer("جارٍ تجهيز صور الفصل...")
        try:
            url = await create_remote_read_session(
                uid, src, [chapters[idx]], info.get("title", "مانجا")
            )
            kb = InlineKeyboardMarkup([[InlineKeyboardButton(
                "📖 فتح القارئ" if get_user_language(uid) != "en" else "📖 Open reader",
                web_app=WebAppInfo(url=url)
            )]])
            await msg.reply_text("📖 اضغط لفتح الفصل داخل تيليجرام." if get_user_language(uid) != "en" else "📖 Tap to read this chapter inside Telegram.", reply_markup=kb)
        except Exception as exc:
            print(f"[Mini App] session creation failed user={uid} source={src} index={idx}: {type(exc).__name__}: {exc}", flush=True)
            await msg.reply_text("❌ تعذر تجهيز القارئ حالياً. حاول مرة أخرى بعد قليل.")
        return

    if data.startswith("chpdf_"):
        p=data.split("_")
        if len(p)<3: return
        src_short, idx_str = p[1], p[2]; idx=int(idx_str)
        src = source_from_code(src_short)
        if not src: await callback.answer("⚠️"); return
        if uid not in user_data: await callback.answer("⚠️",show_alert=True); return
        parallel_allowed = settings.get("allow_parallel_downloads", False); locked = False
        if not parallel_allowed:
            if is_downloading(uid): await callback.answer("⏳",show_alert=True); return
            if not try_lock_download(uid): await callback.answer("⏳",show_alert=True); return
            locked = True
        try:
            chs=user_data[uid].get('chapters',[])
            if idx>=len(chs): await callback.answer("❌"); return
            pdf_func=user_data[uid].get('create_pdf_func')
            if not pdf_func: await callback.answer("⚠️"); return
            target=chs[idx]; disp='?'
            disp=str(target.get("display_text") or target.get("number") or target.get("num_str") or target.get("title") or "?")[:30]
            disp=re.sub(r"_+", " ", disp).strip() or "?"
            # Single-chapter downloads are free; only merged downloads use credits.
            await callback.answer("⏳")
            lt = f"⏳ جاري تحميل الفصل {disp}...\n🔎 جاري استخراج صور الفصل..."
            lm=await msg.reply_text(translate_ui_text(uid,lt))
            image_progress_state = {"last_update": 0}

            async def update_single_image_progress(done, total):
                # Show progress on the first completed image, then throttle edits to every 5 images.
                if done < total and image_progress_state["last_update"] and done - image_progress_state["last_update"] < 5:
                    return
                image_progress_state["last_update"] = done
                percent = min(100, int(done * 100 / max(1, total)))
                filled = min(10, percent // 10)
                bar = "▰" * filled + "▱" * (10 - filled)
                try:
                    await lm.edit_text(
                        translate_ui_text(
                            uid,
                            f"📥 جاري تحميل الفصل {disp}\n\n{bar} {percent}%\n🖼️ الصور المحمّلة: {done}/{total}\n📄 تجهيز PDF..."
                        )
                    )
                except Exception:
                    pass

            try:
                buf = await pdf_func(target, progress=update_single_image_progress)
            except Exception as download_error:
                print(
                    f"[Single download] FAILED user={uid} chapter={disp} "
                    f"error={type(download_error).__name__}: {download_error}",
                    flush=True,
                )
                buf = None
            if not buf:
                await lm.edit_text(translate_ui_text(uid, "❌ فشل التحميل"))
                return
            increment_download_count(uid)
            upload_started = time.perf_counter()
            await lm.edit_text(
                translate_ui_text(uid, "📤 يتم إرسال الملف إلى تيليجرام...\n\n⚡ نسبة الإنجاز: 0%\n") + translate_ui_text(uid,f"📦 الحجم المرسل: 0.0 MB من {buf.getbuffer().nbytes / (1024 * 1024):.1f} MB"),
                parse_mode=None,
            )
            try:
                title_for_caption=user_data.get(uid,{}).get('title','')
                manga_title_quote = html.escape(str(title_for_caption or ''))
                caption_text=build_caption(
                    "single_caption",
                    title=manga_title_quote,
                    chapter=html.escape(str(disp)),
                    bot_username=html.escape(str(BOT_USERNAME or "bot")),
                )
                safe_title=re.sub(r"_+", " ", re.sub(r'[\\/:*?"<>|]', '', title_for_caption)).strip()[:60] or "manga"
                pdf_markup = build_single_pdf_navigation(uid, src, idx, len(chs))
                await send_pdf_direct(cid, document=buf, file_name=f"{disp} - {safe_title}.pdf", caption=caption_text, progress_message=lm, reply_markup=pdf_markup)
                upload_elapsed = time.perf_counter() - upload_started

                await lm.delete()
            except Exception as e:
                await lm.edit_text(translate_ui_text(uid, f"❌ {e}"), parse_mode=None)
            try:
                buf.close()
            except Exception:
                pass
            del buf
            gc.collect()
            return
        finally:
            if locked: unlock_download(uid)

    if data == "mergepdf_confirm":
        info = user_data.get(uid, {})
        pending = info.pop("pending_merge_reader_choice", None)
        if not pending:
            await callback.answer("انتهت صلاحية الاختيار.", show_alert=True); return
        info["awaiting_merge_range"] = {
            "src": pending["src"], "ident": pending.get("ident"),
            "chapters": pending["all_chapters"],
            "selected_chapters": pending["selected_chapters"],
            "merge_method_confirmed": True,
        }
        start_num, end_num = pending["start_num"], pending["end_num"]
        synthetic_message = SimpleNamespace(
            from_user=callback.from_user, text=f"{start_num:g}-{end_num:g}",
            chat=msg.chat, reply_text=msg.reply_text,
        )
        await callback.answer("بدء تجهيز PDF")
        await handle_all_text(client, synthetic_message)
        return

    if data == "mergeread_confirm":
        info = user_data.get(uid, {})
        pending = info.pop("pending_merge_reader_choice", None)
        if not pending:
            await callback.answer("انتهت صلاحية الاختيار.", show_alert=True); return
        try:
            await callback.answer("جارٍ استخراج صور الفصول وتجهيز القارئ...")
            url = await create_remote_read_session(
                uid, pending["src"], pending["selected_chapters"], info.get("title", "مانجا")
            )
            kb = InlineKeyboardMarkup([[InlineKeyboardButton(
                "📖 فتح القارئ", web_app=WebAppInfo(url=url)
            )]])
            info.pop("awaiting_merge_range", None)
            await msg.reply_text(
                f"📖 تم تجهيز القراءة المباشرة لـ {len(pending['selected_chapters'])} فصل.\nلا يتم خصم أي رصيد.",
                reply_markup=kb,
            )
        except Exception as exc:
            print(f"[Mini App] merge session failed user={uid}: {type(exc).__name__}: {exc}", flush=True)
            await msg.reply_text("❌ تعذر تجهيز القراءة المباشرة حالياً. حاول مرة أخرى بعد قليل.")
        return

    if data.startswith(("fav_add_","fav_remove_","toggle_notify_")):
        src_short = data.split("_")[-1] if data.startswith("toggle_notify_") else data.split("_")[2]
        src = source_from_code(src_short)
        ident=user_data.get(uid, {}).get('identifier')
        if not src or not ident: return
        if data.startswith("fav_add_"):
            info=user_data.get(uid,{})
            try:
                lc = await asyncio.to_thread(
                    get_latest_chapter_info, src, ident, info.get("manga_url", "")
                )
            except Exception:
                lc = "0"
            if add_to_favorites(uid,info.get('title','?'),ident,src,info.get('manga_url',''),info.get('cover_url',''),lc): await callback.answer("✅")
            else: await callback.answer(translate_ui_text(uid,"⚠️ موجود"),show_alert=True)
        elif data.startswith("fav_remove_"):
            if remove_from_favorites(uid,ident,src): await callback.answer("✅")
            else: await callback.answer("⚠️",show_alert=True)
        else:
            cur=get_fav_notify(uid,ident,src); set_fav_notify(uid,ident,src,not cur)
            await callback.answer("✅" if not cur else "❌")
        info=user_data.get(uid,{})
        m,_,_=create_chapters_markup(info.get('chapters',[]),info.get('page',0),ident,src,uid)
        try: await msg.edit_caption(caption=msg.caption,reply_markup=m)
        except: pass
        return

    if data.startswith("mrg_"):
        src_short=data.split("_")[1]; src=source_from_code(src_short)
        if not src: await callback.answer("⚠️"); return
        if uid not in user_data: await callback.answer("⚠️", show_alert=True); return
        ident=user_data[uid].get('identifier'); chs=user_data[uid].get('chapters',[])
        if not chs: await callback.answer(translate_ui_text(uid,"لا فصول"), show_alert=True); return
        user_data[uid]['awaiting_merge_range'] = {'src': src, 'ident': ident, 'chapters': chs}
        mr = str(int(get_merge_remaining(uid)))
        mmax = PDF_MAX_CHAPTERS
        await msg.reply_text(translate_ui_text(uid,f"🧩 دمج الفصول\n\n📚 {len(chs)} فصل\n🔢 {mmax} حد أقصى\n💳 رصيد: {mr}\n\n📝 أرسل: البداية-النهاية\nمثال: 1-{mmax}\n\n/cancel"), reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ Close" if get_user_language(uid)=="en" else "❌ إغلاق",callback_data="close_list")]]))
        await callback.answer("⏳"); return

    if data == "src_all":
        q = user_data.get(uid, {}).get("search_query")
        if not q:
            await callback.answer("⚠️", show_alert=True)
            await safe_edit(msg, "/search")
            return
        await callback.answer("⏳")
        await safe_edit(msg, "🌐 جاري البحث في جميع المصادر..." if get_user_language(uid)=="ar" else "🌐 Searching all sources...")
        try:
            sources = await asyncio.to_thread(get_sources, True)
        except Exception:
            sources = []
        async def _search_one_source(source):
            sid = str(source.get("id") or "")
            if not sid:
                return sid, str(source.get("name") or sid), []
            try:
                api = await asyncio.to_thread(get_source, sid)
                found = await asyncio.to_thread(api.search, q)
                return sid, str(source.get("name") or sid), list(found or [])[:10]
            except Exception as exc:
                print(f"Search all sources failed for {sid}: {exc}", flush=True)
                return sid, str(source.get("name") or sid), []
        batches = await asyncio.gather(*[_search_one_source(source) for source in sources])
        combined = []
        kb = []
        for sid, source_name, found in batches:
            for item in found:
                if not isinstance(item, dict):
                    continue
                index = len(combined)
                combined.append(item)
                title = str(item.get("title") or "Manga")
                label = f"📖 {title[:32]} · {source_name[:14]}"
                kb.append([InlineKeyboardButton(label[:60], callback_data=f"sel_{source_code(sid)}_{index}")])
        if not combined:
            try: await msg.delete()
            except: pass
            await client.send_message(cid,
                (f"❌ لم يتم العثور على نتائج في المصادر المتاحة.\n🔎 {q}" if get_user_language(uid)=="ar" else f"❌ No results found in available sources.\n🔎 {q}"),
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔍 بحث جديد" if get_user_language(uid)=="ar" else "🔍 New search", callback_data="main_search")]]))
            return
        user_data.setdefault(uid, {})["search_results"] = combined
        user_data[uid]["source"] = "all"
        kb.append([InlineKeyboardButton("🔍 بحث جديد" if get_user_language(uid)=="ar" else "🔍 New search", callback_data="main_search"),
                   InlineKeyboardButton("❌ إغلاق" if get_user_language(uid)=="ar" else "❌ Close", callback_data="close_list")])
        try: await msg.delete()
        except: pass
        caption = (f"✦ نتائج البحث في جميع المصادر ✦\n\n🔎 البحث: {q}\n📚 عدد النتائج: {len(combined)}" if get_user_language(uid)=="ar" else f"✦ Search results from all sources ✦\n\n🔎 Query: {q}\n📚 Results: {len(combined)}")
        await send_message_with_image(client, cid, caption, "results_image", InlineKeyboardMarkup(kb))
        return

    if data.startswith("src_"):
        src=source_from_code(data[4:]); q=user_data.get(uid,{}).get('search_query')
        if not q: await callback.answer("⚠️",show_alert=True); await safe_edit(msg,"/search"); return
        await callback.answer("⏳"); await safe_edit(msg,f"🔍 {q}")
        res=[]
        source_error = False
        try:
            api=await asyncio.to_thread(get_source,src)
            res=await asyncio.to_thread(api.search,q)
        except Exception as exc:
            source_error = True
            print(f"Source search failed for {src}: {exc}", flush=True)

        if source_error or not res:
            try:
                sources = await asyncio.to_thread(get_sources, True)
            except Exception:
                sources = []
            rows = []
            source_styles = ("primary", "success", "danger")
            for index, source in enumerate(sources):
                sid = str(source.get("id") or "")
                if not sid:
                    continue
                label = f"📚 {source.get('name') or sid}"[:60]
                rows.append([InlineKeyboardButton(label, callback_data=f"src_{source_code(sid)}", style=source_styles[index % len(source_styles)])])
            rows.append([InlineKeyboardButton("🌐 بحث في جميع المصادر" if get_user_language(uid)=="ar" else "🌐 Search all sources", callback_data="src_all", style="success")])
            rows.append([InlineKeyboardButton("❌ إغلاق" if get_user_language(uid)=="ar" else "❌ Close", callback_data="close_list")])
            notice = ("❌ لا توجد نتائج في هذا المصدر." if not source_error else "⚠️ هذا المصدر غير متاح حالياً.")
            if get_user_language(uid) == "en":
                notice = ("❌ No results in this source." if not source_error else "⚠️ This source is currently unavailable.")
            notice += f"\\n🔎 {q}\\n\\n" + ("اختر مصدراً آخر:" if get_user_language(uid)=="ar" else "Choose another source:")
            try: await msg.delete()
            except: pass
            await send_message_with_image(client, cid, notice, "sources_image", InlineKeyboardMarkup(rows))
            return

        user_data[uid]["search_results"]=res; user_data[uid]["source"]=src
        kb=[]
        for i,item in enumerate(res):
            title=str(item.get("title") or "Manga")
            kb.append([InlineKeyboardButton(f"📖 {title[:45]}",callback_data=f"sel_{source_code(src)}_{i}")])
        kb.append([InlineKeyboardButton("🔍 New search" if get_user_language(uid)=="en" else "🔍 بحث جديد",callback_data="main_search"), InlineKeyboardButton("❌ Close" if get_user_language(uid)=="en" else "❌ إغلاق",callback_data="close_list")])
        try: await msg.delete()
        except: pass
        await send_message_with_image(client,cid,translate_ui_text(uid,f"✦ نتائج البحث ✦\\n\\n🔎 البحث: {q}\\n📚 عدد النتائج: {len(res)}"),"results_image",InlineKeyboardMarkup(kb)); return

    # ============ ADMIN ============
    if is_admin_any(uid):
        if data == "admin_toggle_maintenance":
            current = settings.get("maintenance_mode", False); settings["maintenance_mode"] = not current; save_settings()
            await callback.answer("🔒" if not current else "🔓", show_alert=True)
            try: await msg.edit_text("✦ MANGA VIRUS | CONTROL CENTER ✦\n\nاختر القسم المطلوب:", reply_markup=get_admin_panel_kb())
            except: pass
            return
        if data=="admin_post_buttons":
            items = settings.get("custom_post_buttons", [])
            if not isinstance(items, list):
                items = []
            rows = [[InlineKeyboardButton("➕ إضافة زر منشور", callback_data="admin_post_button_add")]]
            for item in items[:20]:
                if not isinstance(item, dict) or not item.get("id"):
                    continue
                label = str(item.get("name") or "زر")[:28]
                rows.append([InlineKeyboardButton(
                    f"🗑️ حذف {label}",
                    callback_data=f"admin_post_button_delete_{str(item['id'])}",
                )])
            rows.append([InlineKeyboardButton("🔙 رجوع", callback_data="admin_panel_back"),
                         InlineKeyboardButton("❌ إغلاق", callback_data="close_list")])
            await msg.edit_text(
                f"📌 إدارة أزرار المنشورات\n\nعدد الأزرار: {len(items)}\n"
                "كل زر ينسخ منشور القناة إلى محادثة المستخدم مباشرةً.",
                reply_markup=InlineKeyboardMarkup(rows),
            )
            await callback.answer("📌")
            return
        if data=="admin_post_button_add":
            user_data[uid] = {"awaiting_custom_post_name": True}
            await msg.delete()
            await client.send_message(
                cid,
                "✍️ أرسل اسم الزر الذي سيظهر للمستخدمين.\n\nللإلغاء أرسل /cancel",
            )
            await callback.answer("➕")
            return
        if data.startswith("admin_post_button_delete_"):
            post_id = data[len("admin_post_button_delete_"):]
            items = settings.get("custom_post_buttons", [])
            if not isinstance(items, list):
                items = []
            updated = [item for item in items if str(item.get("id")) != post_id]
            settings["custom_post_buttons"] = updated
            save_settings()
            await callback.answer("🗑️ تم حذف الزر")
            await msg.edit_text(
                "✅ تم حذف الزر من القائمة الرئيسية.",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("📌 إدارة أزرار المنشورات", callback_data="admin_post_buttons")],
                    [InlineKeyboardButton("🔙 رجوع", callback_data="admin_panel_back")],
                ]),
            )
            return
        if data=="admin_links_section":
            app_link = settings.get("app_message_link") or "غير مضاف"
            video_link = settings.get("tutorial_video_url") or "غير مضاف"
            await msg.edit_text(
                f"🔗 إدارة روابط أزرار المستخدمين\n\n📲 رابط تطبيق البوت: {app_link}\n\n🎬 رابط آخر فيديو تعليمي: {video_link}",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("➕ إضافة/تعديل رابط التطبيق",callback_data="admin_set_app_link")],
                    [InlineKeyboardButton("🗑️ حذف رابط التطبيق",callback_data="admin_del_app_link")],
                    [InlineKeyboardButton("➕ إضافة/تعديل الفيديو التعليمي",callback_data="admin_set_tutorial_link")],
                    [InlineKeyboardButton("🗑️ حذف رابط الفيديو",callback_data="admin_del_tutorial_link")],
                    [InlineKeyboardButton("🔙 رجوع",callback_data="admin_panel_back"), InlineKeyboardButton("❌ إغلاق",callback_data="close_list")],
                ])
            )
            await callback.answer("🔗")
            return
        if data=="admin_set_app_link":
            user_data[uid]={"awaiting_app_message_link":True}
            await msg.delete()
            await client.send_message(cid,
                "📲 أرسل رابط منشور تطبيق البوت من تيليجرام\n"
                "مثال: https://t.me/MangaVirus2/159\n"
                "سيتم نسخ محتوى المنشور للمستخدم عند ضغط الزر.\n\nللإلغاء أرسل /cancel"
            )
            await callback.answer("📲")
            return
        if data=="admin_set_tutorial_link":
            user_data[uid]={"awaiting_tutorial_video_url":True}
            await msg.delete()
            await client.send_message(cid,
                "🎬 أرسل رابط الفيديو التعليمي (YouTube أو Telegram أو أي رابط يبدأ بـ https://).\n"
                "سيظهر زر «آخر فيديو تعليمي» للمستخدمين بعد حفظ الرابط.\n\nللإلغاء أرسل /cancel"
            )
            await callback.answer("🎬")
            return
        if data=="admin_del_app_link":
            settings["app_message_link"]=None
            save_settings()
            await msg.edit_text("🗑️ تم حذف رابط تطبيق البوت، واختفى الزر من القائمة الرئيسية.",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 رجوع",callback_data="admin_links_section")]]))
            await callback.answer("✅")
            return
        if data=="admin_del_tutorial_link":
            settings["tutorial_video_url"]=None
            save_settings()
            await msg.edit_text("🗑️ تم حذف رابط الفيديو التعليمي، واختفى الزر من القائمة الرئيسية.",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 رجوع",callback_data="admin_links_section")]]))
            await callback.answer("✅")
            return
        if data=="admin_gift_links":
            links=get_all_gift_links()
            await msg.edit_text(f"🎁 إدارة روابط الهدايا ({len(links)})",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("➕ إنشاء رابط", callback_data="admin_gift_link_create")],
                    [InlineKeyboardButton("📋 عرض/إدارة", callback_data="admin_gift_link_list")],
                    [InlineKeyboardButton("🗑️ حذف", callback_data="admin_gift_link_delete_menu")],
                    [InlineKeyboardButton("🔙 رجوع", callback_data="admin_panel_back"), InlineKeyboardButton("❌ إغلاق", callback_data="close_list")]]))
            await callback.answer("🎁"); return
        if data.startswith("admin_gift_manage_"):
            code = data.replace("admin_gift_manage_", ""); link = get_gift_link(code)
            if not link: await callback.answer("⚠️", show_alert=True); return
            allowed = get_gift_allowed_users(code); allowed_txt = f"{len(allowed)} مستخدم" if allowed else "الجميع"
            ch = link.get('channel_id') or "غير محدد"; en = "✅" if link.get('post_enabled') else "❌"
            interval = link.get('post_interval_hours', 2); mode = link.get('post_mode') or 'auto'
            mode_txt = "🤖 تلقائي" if mode == 'auto' else "👤 يدوي"
            rem = max(0, int(link['expires_at'] - time.time())); h_rem = rem // 3600; m_rem = (rem % 3600) // 60
            bot_user = BOT_USERNAME or "bot"; current_url = f"https://t.me/{bot_user}?start=gift_{code}"
            txt = (f"⚙️ إدارة الرابط {code}\n\n🔗 {current_url}\n\n📖 {link['single_amount']}\n🧩 {link['merge_amount']}\n👥 {link['used_count']}/{link['max_users']}\n⏰ {h_rem}س {m_rem}د\n\n🛡️ {allowed_txt}\n📢 {ch}\n⏯ {en}\n📣 {mode_txt}\n🔄 كل {interval} ساعة")
            kb_rows = [
                [InlineKeyboardButton("📤 مشاركة الرابط", url=f"https://t.me/share/url?url={quote(current_url)}&text={quote('🎁 هدية!')}")],
                [InlineKeyboardButton("👥 مستخدمين", callback_data=f"admin_gift_users_{code}"), InlineKeyboardButton("📢 قناة", callback_data=f"admin_gift_setchannel_{code}")],
                [InlineKeyboardButton("⏯ تفعيل/تعطيل", callback_data=f"admin_gift_toggle_{code}")],
                [InlineKeyboardButton(f"📣 الوضع", callback_data=f"admin_gift_mode_{code}")],
                [InlineKeyboardButton("⏰ كل كم ساعة", callback_data=f"admin_gift_interval_{code}")],
            ]
            if mode == 'auto':
                if link.get('post_enabled') and link.get('channel_id'):
                    kb_rows.append([InlineKeyboardButton("📤 انشر الآن", callback_data=f"admin_gift_publish_{code}")])
            else:
                kb_rows.append([InlineKeyboardButton("🔄 توليد رابط جديد", callback_data=f"admin_gift_publish_{code}")])
            kb_rows.append([InlineKeyboardButton("🔙 رجوع", callback_data="admin_gift_links")])
            await msg.edit_text(txt, reply_markup=InlineKeyboardMarkup(kb_rows))
            await callback.answer("⚙️"); return
        if data.startswith("admin_gift_users_set_"):
            code = data.replace("admin_gift_users_set_", ""); user_data[uid] = {"awaiting_gift_allowed_users": code}
            await msg.delete(); await msg.reply_text("👥 أرسل المعرّفات مفصولة بمسافة:\n123456789 @user1\n\n/cancel")
            await callback.answer("👥"); return
        if data.startswith("admin_gift_users_clear_"):
            code = data.replace("admin_gift_users_clear_", ""); clear_gift_allowed_users(code)
            await msg.edit_text("✅ مفتوح للجميع", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙", callback_data=f"admin_gift_manage_{code}")],[InlineKeyboardButton("❌", callback_data="close_list")]]))
            await callback.answer("✅"); return
        if data.startswith("admin_gift_users_"):
            code = data.replace("admin_gift_users_", ""); allowed = get_gift_allowed_users(code)
            if allowed: txt = f"👥 المستخدمون المسموح لهم ({len(allowed)})\n\n" + "\n".join(f"• {u}" for u in allowed[:30])
            else: txt = "👥 مفتوح للجميع"
            await msg.edit_text(txt, reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("➕ إضافة", callback_data=f"admin_gift_users_set_{code}")],
                [InlineKeyboardButton("🗑️ مسح", callback_data=f"admin_gift_users_clear_{code}")],
                [InlineKeyboardButton("🔙 رجوع", callback_data=f"admin_gift_manage_{code}")]]))
            await callback.answer("👥"); return
        if data.startswith("admin_gift_setchannel_"):
            code = data.replace("admin_gift_setchannel_", ""); user_data[uid] = {"awaiting_gift_channel": code}
            await msg.delete(); await msg.reply_text("📢 معرّف القناة:\n@channel أو -100...\n\n⚠️ البوت أدمن\n\n/cancel")
            await callback.answer("📢"); return
        if data.startswith("admin_gift_toggle_"):
            code = data.replace("admin_gift_toggle_", ""); res = toggle_gift_post(code)
            if res is None: await callback.answer("⚠️ حدد قناة أولاً", show_alert=True); return
            await callback.answer("✅" if res else "❌", show_alert=True)
            await _reopen_admin_page(client, uid, msg, f"admin_gift_manage_{code}"); return
        if data.startswith("admin_gift_mode_"):
            code = data.replace("admin_gift_mode_", ""); link = get_gift_link(code)
            if not link: await callback.answer("⚠️", show_alert=True); return
            new_mode = 'manual' if (link.get('post_mode') or 'auto') == 'auto' else 'auto'
            set_gift_post_mode(code, new_mode)
            await callback.answer("👤 يدوي" if new_mode=='manual' else "🤖 تلقائي", show_alert=True)
            await _reopen_admin_page(client, uid, msg, f"admin_gift_manage_{code}"); return
        if data.startswith("admin_gift_publish_"):
            code = data.replace("admin_gift_publish_", ""); link = get_gift_link(code)
            if not link: await callback.answer("⚠️", show_alert=True); return
            mode = link.get('post_mode') or 'auto'
            ok, err, new_code = await publish_gift_now(client, uid, code)
            if ok: await callback.answer("✅ نُشر" if mode=='auto' else "✅ أُرسل لك", show_alert=True)
            else: await callback.answer(f"❌ {err}", show_alert=True)
            await _reopen_admin_page(client, uid, msg, "admin_gift_links"); return
        if data.startswith("admin_gift_interval_"):
            code = data.replace("admin_gift_interval_", ""); user_data[uid] = {"awaiting_gift_post_interval": code}
            await msg.delete(); await msg.reply_text("⏰ كل كم ساعة؟ (1-24)\n\n/cancel")
            await callback.answer("⏰"); return
        if data=="admin_gift_link_create":
            user_data[uid]={"gift_link_step":"single"}; await msg.delete()
            await msg.reply_text("🎁 إنشاء رابط\n\n📖 الفصول المفردة لكل مستخدم؟\n(0 للتخطي)\n\n/cancel")
            await callback.answer("🎁"); return
        if data=="admin_gift_link_list":
            links=get_all_gift_links()
            if not links:
                await msg.edit_text("🎁 لا توجد روابط هدايا حالياً\n\nأنشئ رابطاً جديداً ليظهر هنا.", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙", callback_data="admin_gift_links")],[InlineKeyboardButton("❌", callback_data="close_list")]]))
                await callback.answer("📭"); return
            kb=[]
            for l in links:
                rem=max(0, int(l['expires_at']-time.time())); h=rem//3600; m=(rem%3600)//60
                exp = "منتهي" if rem<=0 else f"{h}س{m}د"
                mode_icon = "🤖" if (l.get('post_mode') or 'auto') == 'auto' else "👤"
                kb.append([InlineKeyboardButton(f"{mode_icon} {l['code']} — {l['used_count']}/{l['max_users']} — {exp}", callback_data=f"admin_gift_manage_{l['code']}")])
            kb.append([InlineKeyboardButton("🔙", callback_data="admin_gift_links"), InlineKeyboardButton("❌", callback_data="close_list")])
            await msg.edit_text("📋 اختر الرابط الذي تريد إدارته:", reply_markup=InlineKeyboardMarkup(kb)); await callback.answer("📋"); return
        if data=="admin_gift_link_delete_menu":
            links=get_all_gift_links()
            if not links: await msg.edit_text("🎁 لا توجد روابط هدايا لحذفها\n\nأنشئ رابطاً أولاً قبل استخدام الحذف."); await callback.answer("📭"); return
            kb=[[InlineKeyboardButton(f"🗑️ {l['code']}", callback_data=f"admin_gift_link_del_{l['code']}")] for l in links]
            kb.append([InlineKeyboardButton("🔙", callback_data="admin_gift_links")])
            await msg.edit_text("🗑️ اختر العنصر الذي تريد حذفه:", reply_markup=InlineKeyboardMarkup(kb)); await callback.answer("🗑️"); return
        if data.startswith("admin_gift_link_del_"):
            code=data.replace("admin_gift_link_del_","")
            if delete_gift_link(code):
                await msg.edit_text(f"✅ حُذف {code}", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙", callback_data="admin_gift_links")],[InlineKeyboardButton("❌", callback_data="close_list")]]))
            else: await msg.edit_text("⚠️ تعذّر تنفيذ الطلب\nراجع البيانات المطلوبة وحاول مجدداً.")
            await callback.answer("✅"); return
        if data=="gift_expiry_hours":
            if not user_data.get(uid,{}).get("gift_link_step"): await callback.answer("⚠️", show_alert=True); return
            user_data[uid]["gift_expiry_unit"]="hours"; user_data[uid]["gift_link_step"]="expiry_value"; await msg.delete()
            await msg.reply_text("⏰ الساعات:\nمثال: 24\n\n/cancel"); await callback.answer("⏰"); return
        if data=="gift_expiry_minutes":
            if not user_data.get(uid,{}).get("gift_link_step"): await callback.answer("⚠️", show_alert=True); return
            user_data[uid]["gift_expiry_unit"]="minutes"; user_data[uid]["gift_link_step"]="expiry_value"; await msg.delete()
            await msg.reply_text("⏱️ الدقائق:\nمثال: 30\n\n/cancel"); await callback.answer("⏱️"); return
        if data=="admin_merge_counters":
            await msg.edit_text(f"🧮 إعدادات العدادات والحدود\n\n📖 {settings.get('daily_reward_amount',100)}\n🧩 {settings.get('merge_daily_limit',50)}\n📎 {PDF_MAX_CHAPTERS}",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("✏️ تعديل حد الدمج",callback_data="admin_edit_merge_limit")],[InlineKeyboardButton("✏️ تعديل حد الملف",callback_data="admin_edit_merge_max")],[InlineKeyboardButton("✏️ تعديل حد الفردي",callback_data="admin_edit_daily_amount")],[InlineKeyboardButton("🔙 رجوع",callback_data="admin_panel_back"), InlineKeyboardButton("❌ إغلاق",callback_data="close_list")]]))
            await callback.answer("🧮"); return
        if data=="admin_edit_merge_limit":
            await msg.delete(); await msg.reply_text(f"✏️ min 2\nالحالي: {settings.get('merge_daily_limit',50)}\n\n/cancel")
            user_data[uid]={"awaiting_merge_limit":True}; await callback.answer("✏️"); return
        if data=="admin_edit_merge_max":
            await msg.delete(); await msg.reply_text(f"✏️ min 2\nالحالي: {PDF_MAX_CHAPTERS}\n\n/cancel")
            user_data[uid]={"awaiting_merge_max":True}; await callback.answer("✏️"); return
        if data=="admin_edit_daily_amount":
            await msg.delete(); await msg.reply_text(f"✏️ الحالي: {settings.get('daily_reward_amount',100)}\n\n/cancel")
            user_data[uid]={"awaiting_daily_amount":True}; await callback.answer("✏️"); return
        if data=="admin_merge_gifts":
            await msg.edit_text("🧩 هدية دمج الفصول", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🎯 فرد",callback_data="admin_merge_gift_one"), InlineKeyboardButton("🎁 جميع",callback_data="admin_merge_gift_all")],[InlineKeyboardButton("🔙",callback_data="admin_panel_back"), InlineKeyboardButton("❌",callback_data="close_list")]]))
            await callback.answer("🧩"); return
        if data=="admin_merge_gift_one":
            await msg.delete(); await msg.reply_text("🎯 إرسال هدية دمج إلى عضو\nأرسل آيدي المستخدم أو @username.\n\nللإلغاء أرسل /cancel")
            user_data[uid]={"awaiting_merge_gift_one_id":True}; await callback.answer("🎯"); return
        if data=="admin_merge_gift_all":
            await msg.delete(); await msg.reply_text("🎁 هدية دمج لجميع الأعضاء\nأرسل عدد فصول الدمج التي تريد إضافتها لكل مستخدم.\n\nللإلغاء أرسل /cancel")
            user_data[uid]={"awaiting_merge_gift_all":True}; await callback.answer("🎁"); return
        if data=="admin_panel_back":
            try: await msg.delete()
            except: pass
            await msg.reply_text("✦ MANGA VIRUS | CONTROL CENTER ✦\n\nاختر القسم المطلوب:",reply_markup=get_admin_panel_kb())
            await callback.answer("🔙"); return
        if data=="sec_broadcast_stats":
            await msg.edit_text(
                "📊 الإحصائيات والبث\nاختر الإجراء:",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("📢 إعلان",callback_data="admin_broadcast"), InlineKeyboardButton("📊 الإحصائيات",callback_data="admin_stats")],[InlineKeyboardButton("🧹 تنظيف",callback_data="admin_cleanup")],[InlineKeyboardButton("❌",callback_data="close_list")]]))
            await callback.answer("📊"); return
        if data=="admin_broadcast":
            await msg.delete(); await msg.reply_text("📢 إرسال إعلان للمستخدمين\nأرسل نص الإعلان الذي تريد نشره للجميع.\n\nللإلغاء أرسل /cancel")
            user_data[uid]={'awaiting_broadcast':True}; await callback.answer("📢"); return
        if data=="admin_stats":
            await msg.edit_text(build_admin_stats_text(), reply_markup=get_admin_stats_keyboard())
            await callback.answer("🔄 تم تحديث الإحصائيات"); return
        if data=="admin_reset_section":
            await msg.edit_text("♻️ تصفير الفصول", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("♻️ الجميع",callback_data="admin_reset_all_confirm"), InlineKeyboardButton("👤 عضو",callback_data="admin_reset_one")],[InlineKeyboardButton("❌",callback_data="close_list")]]))
            await callback.answer("♻️"); return
        if data=="admin_reset_all_confirm":
            await msg.edit_text(f"♻️ تأكيد تصفير الأرصدة\nهل تريد تصفير أرصدة جميع المستخدمين وعددهم {get_users_count()}؟ لا يمكن التراجع عن هذه العملية.", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("✅",callback_data="admin_reset_all_do")],[InlineKeyboardButton("❌",callback_data="admin_reset_section")]]))
            await callback.answer("⚠️"); return
        if data=="admin_reset_all_do":
            await callback.answer("⏳")
            try:
                count=reset_all_balances(); await msg.edit_text(f"✅ {count}", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌",callback_data="close_list")]]))
            except Exception as e: await msg.edit_text(f"⚠️ تعذّر حذف النسخ الاحتياطية:\n{e}")
            return
        if data=="admin_reset_one":
            await msg.delete(); await msg.reply_text("👤 تصفير رصيد مستخدم محدد\nأرسل آيدي المستخدم أو @username.\n\nللإلغاء أرسل /cancel")
            user_data[uid]={"awaiting_reset_user":True}; await callback.answer("👤"); return
        if data=="admin_ban_section":
            await msg.edit_text(f"🚫 إدارة المحظورين ({len(get_all_banned())})", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🚫 حظر",callback_data="admin_ban_user"), InlineKeyboardButton("✅ فك",callback_data="admin_unban_user")],[InlineKeyboardButton("📋",callback_data="admin_banned_list"), InlineKeyboardButton("❌",callback_data="close_list")]]))
            await callback.answer("🚫"); return
        if data=="admin_ban_user":
            await msg.delete(); await msg.reply_text("🚫 حظر مستخدم\nأرسل آيدي المستخدم أو @username الذي تريد حظره.\n\nللإلغاء أرسل /cancel")
            user_data[uid]={"awaiting_ban_user":True}; await callback.answer("🚫"); return
        if data=="admin_unban_user":
            await msg.delete(); await msg.reply_text("🔓 رفع الحظر عن مستخدم\nأرسل آيدي المستخدم أو @username.\n\nللإلغاء أرسل /cancel")
            user_data[uid]={"awaiting_unban_user":True}; await callback.answer("✅"); return
        if data=="admin_banned_list":
            blist=get_all_banned()
            if not blist:
                await msg.edit_text("🛡️ قائمة الحظر فارغة\n\nلا يوجد مستخدمون محظورون حالياً.",reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌",callback_data="close_list")]]))
                await callback.answer("📋"); return
            txt=f"📋 ({len(blist)})\n\n" + "\n".join(f"{i}. {b}" for i,b in enumerate(blist,1))
            await msg.edit_text(txt); await callback.answer("📋"); return
        if data=="admin_captions_section":
            await msg.edit_text(f"📄 إدارة وصف ملفات الفصول\n\nالوصف الحالي:\n{settings.get('single_caption','')[:200]}", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("✏️ تعديل الوصف",callback_data="admin_edit_single_caption")],[InlineKeyboardButton("♻️ استعادة الافتراضي",callback_data="admin_reset_captions")],[InlineKeyboardButton("❌ إغلاق",callback_data="close_list")]]))
            await callback.answer("📄"); return
        if data=="admin_edit_single_caption":
            await msg.delete(); await msg.reply_text("✏️ تعديل وصف ملف الفصل\nاستخدم {chapter} لرقم الفصل و{title} لاسم المانجا.\nأرسل نص الوصف الجديد.\n\nللإلغاء أرسل /cancel")
            user_data[uid]={"awaiting_single_caption":True}; await callback.answer("✏️"); return
        if data=="admin_reset_captions":
            settings["single_caption"]=NEW_SINGLE_CAPTION; save_settings()
            await msg.edit_text("♻️ تمت استعادة وصف الفصل الافتراضي بنجاح.",reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌",callback_data="close_list")]]))
            await callback.answer("✅"); return
        if data=="admin_images_section":
            def st(k): return "✅" if settings.get(k) else "❌"
            await msg.edit_text(f"🖼️ إدارة صور البوت\n\nBDF:{st('bdf_image')} ترحيب:{st('welcome_image')} مفضلة:{st('favorites_image')}\nنتائج:{st('results_image')} مصادر:{st('sources_image')} اشتراك:{st('force_sub_image')}",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🖼️ BDF",callback_data="img_menu_bdf"), InlineKeyboardButton("🖼️ ترحيب",callback_data="img_menu_welcome")],[InlineKeyboardButton("🖼️ مفضلة",callback_data="img_menu_favorites")],[InlineKeyboardButton("🖼️ نتائج",callback_data="img_menu_results"), InlineKeyboardButton("🖼️ مصادر",callback_data="img_menu_sources")],[InlineKeyboardButton("🖼️ اشتراك",callback_data="img_menu_sub")],[InlineKeyboardButton("❌ إغلاق",callback_data="close_list")]]))
            await callback.answer("🖼️"); return
        if data.startswith("img_menu_"):
            km={"bdf":("bdf_image","BDF","admin_add_bdf","admin_del_bdf"),"welcome":("welcome_image","ترحيب","admin_set_welcome_image","admin_del_welcome_image"),"favorites":("favorites_image","مفضلة","admin_set_favorites_image","admin_del_favorites_image"),"results":("results_image","نتائج","admin_set_results_image","admin_del_results_image"),"sources":("sources_image","مصادر","admin_set_sources_image","admin_del_sources_image"),"sub":("force_sub_image","اشتراك","admin_set_sub_image","admin_del_sub_image")}
            k=data.replace("img_menu_","")
            if k not in km: await callback.answer("⚠️"); return
            sk,ttl,scb,dcb=km[k]; has="✅" if settings.get(sk) else "❌"
            await msg.edit_text(f"🖼️ {ttl}: {has}", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("➕ رفع صورة",callback_data=scb), InlineKeyboardButton("🗑️ حذف الصورة",callback_data=dcb)],[InlineKeyboardButton("❌ إغلاق",callback_data="close_list")]]))
            await callback.answer("🖼️"); return
        if data=="admin_messages_section":
            await msg.edit_text("📝 إدارة رسائل البوت\n\nعدّل رسالة الترحيب أو رسالة الاشتراك الإجباري. اختر الرسالة التي تريد تغييرها.", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("📝 رسالة الترحيب",callback_data="admin_set_welcome"), InlineKeyboardButton("📢 رسالة الاشتراك",callback_data="admin_set_sub_message")],[InlineKeyboardButton("❌ إغلاق",callback_data="close_list")]]))
            await callback.answer("📝"); return
        if data=="admin_download_settings":
            parallel = settings.get("allow_parallel_downloads", False); status = "✅" if parallel else "❌"
            btn_text = "🔒 تعطيل" if parallel else "🔓 تفعيل"
            await msg.edit_text(f"⚙️ التحميل\n\nمتوازي: {status}", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(btn_text, callback_data="admin_toggle_parallel")],[InlineKeyboardButton("🔙", callback_data="admin_panel_back"), InlineKeyboardButton("❌", callback_data="close_list")]]))
            await callback.answer("⚙️"); return
        if data=="admin_toggle_parallel":
            settings["allow_parallel_downloads"] = not settings.get("allow_parallel_downloads", False); save_settings()
            await callback.answer("✅" if settings["allow_parallel_downloads"] else "❌", show_alert=True)
            await _reopen_admin_page(client, uid, msg, "admin_download_settings"); return
        if data=="admin_rewards_section":
            amt=settings.get("daily_reward_amount",100); iv=settings.get("daily_reward_interval",86400)//3600
            await msg.edit_text(f"🎁 إعدادات المكافآت اليومية\n\n💰 {amt}\n⏰ {iv} ساعة\n🔗 مفرد: {settings.get('referral_bonus_single',50)}\n🔗 دمج: {settings.get('referral_bonus_merge',20)}",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("💰",callback_data="admin_edit_reward_amount"), InlineKeyboardButton("⏰",callback_data="admin_edit_reward_interval")],[InlineKeyboardButton("🔗 مفرد",callback_data="admin_edit_ref_single"), InlineKeyboardButton("🔗 دمج",callback_data="admin_edit_ref_merge")],[InlineKeyboardButton("❌",callback_data="close_list")]]))
            await callback.answer("🎁"); return
        if data=="admin_edit_reward_amount":
            await msg.delete(); await msg.reply_text(f"💰 تعديل رصيد الفصول اليومي\nالقيمة الحالية: {settings.get('daily_reward_amount',100)}\nأرسل القيمة الجديدة.\n\nللإلغاء أرسل /cancel")
            user_data[uid]={"awaiting_reward_amount":True}; await callback.answer("💰"); return
        if data=="admin_edit_reward_interval":
            await msg.delete(); await msg.reply_text(f"⏰ تعديل مدة تجديد الرصيد\nالمدة الحالية: {settings.get('daily_reward_interval',86400)//3600} ساعة.\nأرسل المدة الجديدة بالساعات.\n\nللإلغاء أرسل /cancel")
            user_data[uid]={"awaiting_reward_interval":True}; await callback.answer("⏰"); return
        if data=="admin_edit_ref_single":
            await msg.delete(); await msg.reply_text(f"🔗 تعديل مكافأة إحالة التحميل الفردي\nالقيمة الحالية: {settings.get('referral_bonus_single',50)} فصل.\nأرسل المكافأة الجديدة.\n\nللإلغاء أرسل /cancel")
            user_data[uid]={"awaiting_ref_single_amount":True}; await callback.answer("🔗"); return
        if data=="admin_edit_ref_merge":
            await msg.delete(); await msg.reply_text(f"🧩 تعديل مكافأة إحالة الدمج\nالقيمة الحالية: {settings.get('referral_bonus_merge',20)} فصل دمج.\nأرسل المكافأة الجديدة.\n\nللإلغاء أرسل /cancel")
            user_data[uid]={"awaiting_ref_merge_amount":True}; await callback.answer("🔗"); return
        if data=="admin_gifts_section":
            await msg.edit_text("🎉 قسم هدايا الفصول", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🎁 جميع",callback_data="admin_gift_all"), InlineKeyboardButton("🎯 فرد",callback_data="admin_gift_one")],[InlineKeyboardButton("❌",callback_data="close_list")]]))
            await callback.answer("🎉"); return
        if data=="admin_gift_all":
            await msg.delete(); await msg.reply_text("🎁 هدية دمج لجميع الأعضاء\nأرسل عدد فصول الدمج التي تريد إضافتها لكل مستخدم.\n\nللإلغاء أرسل /cancel")
            user_data[uid]={"awaiting_gift_all":True}; await callback.answer("🎁"); return
        if data=="admin_gift_one":
            await msg.delete(); await msg.reply_text("🎯 إرسال هدية دمج إلى عضو\nأرسل آيدي المستخدم أو @username.\n\nللإلغاء أرسل /cancel")
            user_data[uid]={"awaiting_gift_one_id":True}; await callback.answer("🎯"); return
        if data=="admin_manage_admins":
            await msg.edit_text(f"👮‍♂️ الأدمنز (رئيسي: {len(ADMINS)} | مضاف: {len(get_all_added_admins())})", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("➕ إضافة أدمن",callback_data="admin_add_new"), InlineKeyboardButton("🗑️ حذف أدمن",callback_data="admin_remove_one")],[InlineKeyboardButton("📋 قائمة الأدمنز",callback_data="admin_list_admins"), InlineKeyboardButton("❌ إغلاق",callback_data="close_list")]]))
            await callback.answer("👮"); return
        if data=="admin_add_new":
            await msg.delete(); await msg.reply_text("👮 إضافة أدمن جديد\nأرسل آيدي المستخدم أو @username.\n\nللإلغاء أرسل /cancel")
            user_data[uid]={"awaiting_add_admin":True}; await callback.answer("➕"); return
        if data=="admin_remove_one":
            alist=get_all_added_admins()
            if not alist: await msg.edit_text("👮 لا يوجد أدمنز مضافون حالياً."); await callback.answer("⚠️"); return
            kb=[[InlineKeyboardButton(f"🗑️ {a}",callback_data=f"adm_del_{a}")] for a in alist]
            kb.append([InlineKeyboardButton("❌",callback_data="close_list")])
            await msg.edit_text("🗑️ اختر العنصر الذي تريد حذفه:",reply_markup=InlineKeyboardMarkup(kb)); await callback.answer("🗑️"); return
        if data.startswith("adm_del_"):
            try:
                a=int(data[8:])
                if remove_added_admin(a):
                    await msg.edit_text(f"👮 تم حذف الأدمن {a} من قائمة المشرفين.")
                    try: await client.send_message(a,"👮 تم إلغاء صلاحيات الأدمن الخاصة بك.\nلم تعد قادراً على استخدام لوحة الإدارة.")
                    except: pass
                else: await msg.edit_text("⚠️ تعذّر تنفيذ الطلب\nراجع البيانات المطلوبة وحاول مجدداً.")
            except: pass
            await callback.answer("✅"); return
        if data=="admin_list_admins":
            txt="👮‍♂️ قائمة الأدمنز المسجلين\n\n"
            for a in ADMINS + get_all_added_admins(): txt+=f"• {a}\n"
            await msg.edit_text(txt); await callback.answer("📋"); return
        if data=="admin_backup_section":
            bc=len(get_all_bots()); cnt=len([f for f in os.listdir(BACKUP_DIR) if f.endswith(".zip")]) if os.path.exists(BACKUP_DIR) else 0
            await msg.edit_text(f"💾 حالة النسخ الاحتياطي\n\n📦 النسخ المحفوظة: {cnt}\n🤖 بوتات النسخ المتاحة: {bc}", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(f"📤 إنشاء وإرسال ({bc})",callback_data="backup_create_send")],[InlineKeyboardButton("📥 استعادة نسخة",callback_data="backup_restore")],[InlineKeyboardButton("🗑️ حذف كل النسخ",callback_data="backup_delete_all")],[InlineKeyboardButton("❌ إغلاق",callback_data="close_list")]]))
            await callback.answer("💾"); return
        if data=="backup_create_send":
            if not get_all_bots(): await callback.answer("⚠️",show_alert=True); return
            await callback.answer("⏳"); await msg.edit_text("⏳ جارٍ تنفيذ العملية\nيرجى الانتظار حتى يكتمل الطلب.")
            s,f,_=await send_zip_via_added_bots(manual=True)
            await msg.edit_text(f"📦 انتهت عملية إنشاء وإرسال النسخ\n✅ نجح الإرسال: {s}\n❌ فشل الإرسال: {f}"); return
        if data=="backup_restore":
            await msg.delete(); await msg.reply_text("📥 استعادة نسخة احتياطية\nأرسل ملف النسخة بصيغة ZIP.\n\nللإلغاء أرسل /cancel")
            user_data[uid]={"awaiting_backup_restore":True}; await callback.answer("📥"); return
        if data=="backup_delete_all":
            try:
                fs=[f for f in os.listdir(BACKUP_DIR) if f.endswith(".zip")]
                for f in fs: os.remove(os.path.join(BACKUP_DIR,f))
                await msg.edit_text(f"🗑️ اكتمل حذف النسخ الاحتياطية\nتم حذف {len(fs)} ملف ZIP.")
            except Exception as e: await msg.edit_text(f"❌ {e}")
            await callback.answer("✅"); return
        if data=="admin_bots_section":
            await msg.edit_text(f"🤖 إدارة بوتات النسخ ({len(get_all_bots())})", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("➕ إضافة بوت",callback_data="bots_add_token"), InlineKeyboardButton("🗑️ حذف بوت",callback_data="bots_remove")],[InlineKeyboardButton("📋 قائمة البوتات",callback_data="bots_list"), InlineKeyboardButton("❌ إغلاق",callback_data="close_list")]]))
            await callback.answer("🤖"); return
        if data=="bots_add_token":
            await msg.delete(); await msg.reply_text("➕ اسم | توكن | آيدي\n\n/cancel")
            user_data[uid]={"awaiting_bot_token":True}; await callback.answer("➕"); return
        if data=="bots_remove":
            bots=get_all_bots()
            if not bots: await msg.edit_text("🤖 لا توجد بوتات نسخ مسجلة حالياً.\n\nيمكنك إضافة بوت جديد من زر الإضافة."); await callback.answer("⚠️"); return
            kb=[[InlineKeyboardButton(f"🗑️ {info.get('name','?')}",callback_data=f"bot_del_{bid}")] for bid,info in bots.items()]
            kb.append([InlineKeyboardButton("❌",callback_data="close_list")])
            await msg.edit_text("🗑️ اختر العنصر الذي تريد حذفه:",reply_markup=InlineKeyboardMarkup(kb)); await callback.answer("🗑️"); return
        if data.startswith("bot_del_"):
            bid=data[8:]; ok,info=remove_bot_token(bid)
            await msg.edit_text("🤖 تم حذف البوت من قائمة النسخ." if ok else "⚠️ تعذّر حذف البوت.\nقد يكون غير موجود في القائمة."); await callback.answer("✅" if ok else "⚠️"); return
        if data=="bots_list":
            bots=get_all_bots()
            if not bots: await msg.edit_text("🤖 لا توجد بوتات نسخ مسجلة حالياً.\n\nيمكنك إضافة بوت جديد من زر الإضافة."); await callback.answer("📋"); return
            txt=f"🤖 قائمة بوتات النسخ المسجلة\n\n"
            for bid,info in bots.items(): txt+=f"🤖 {info.get('name','?')}\n🆔 {bid}\n📬 {info.get('target_id','—')}\n\n"
            await msg.edit_text(txt[:4000]); await callback.answer("📋"); return
        if data=="admin_forcesub_section":
            chs=settings.get("force_sub_channels",[]); ch_list="\n".join(f"• {ch}" for ch in chs[:5]) or "_لا قنوات_"
            await msg.edit_text(f"📢 الاشتراك الإجباري ({len(chs)})\n\n{ch_list}", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("➕ إضافة قناة",callback_data="admin_add_sub_channel"), InlineKeyboardButton("🗑️ حذف قناة",callback_data="admin_del_sub_channel")],[InlineKeyboardButton("✏️ تعديل أسماء الأزرار",callback_data="admin_edit_sub_btns")],[InlineKeyboardButton("📝 نص رسالة الاشتراك",callback_data="admin_set_sub_message"), InlineKeyboardButton("🖼️ صورة الاشتراك",callback_data="admin_set_sub_image")],[InlineKeyboardButton("❌ إغلاق",callback_data="close_list")]]))
            await callback.answer("📢"); return
        if data=="admin_edit_sub_btns":
            chs=settings.get("force_sub_channels",[])
            if not chs: await callback.answer("⚠️", show_alert=True); return
            kb=[]
            for ch in chs:
                c_ch = ch[1:] if ch.startswith("@") else ch
                name = settings.get("force_sub_buttons", {}).get(ch, f"اشترك في {ch}")
                kb.append([InlineKeyboardButton(name, callback_data=f"edit_sub_btn_{c_ch}")])
            kb.append([InlineKeyboardButton("🔙",callback_data="admin_forcesub_section")])
            await msg.edit_text("🧭 اختر القناة التي تريد تعديل اسم زرها:", reply_markup=InlineKeyboardMarkup(kb)); await callback.answer("✏️"); return
        if data.startswith("edit_sub_btn_"):
            c_ch = data.replace("edit_sub_btn_", ""); ch = f"@{c_ch}"
            user_data[uid] = {"awaiting_sub_btn_name": ch}; await msg.delete()
            await msg.reply_text(f"🔘 تعديل اسم زر قناة الاشتراك\nالقناة: {ch}\nأرسل الاسم الجديد الذي سيظهر على الزر.\n\nللإلغاء أرسل /cancel"); await callback.answer("✏️"); return
        if data=="admin_add_sub_channel":
            await msg.delete(); await msg.reply_text("📢 أرسل معرف القناة\nمثال: @my_channel\nتأكد أن البوت مشرف في القناة.\n\nللإلغاء أرسل /cancel")
            user_data[uid]={"awaiting_sub_channel_add":True}; await callback.answer("➕"); return
        if data=="admin_del_sub_channel":
            chs=settings.get("force_sub_channels",[])
            if not chs: await msg.edit_text("📢 لا توجد قنوات اشتراك إجباري\n\nأضف قناة أولاً حتى تتمكن من إدارتها."); await callback.answer("⚠️"); return
            kb=[[InlineKeyboardButton(f"🗑️ {ch}",callback_data=f"del_sub_{ch}")] for ch in chs]
            kb.append([InlineKeyboardButton("❌",callback_data="close_list")])
            await msg.edit_text("🗑️ اختر العنصر الذي تريد حذفه:",reply_markup=InlineKeyboardMarkup(kb)); await callback.answer("🗑️"); return
        if data.startswith("del_sub_"):
            ch=data[8:]; chs=settings.get("force_sub_channels",[])
            if ch in chs:
                chs.remove(ch); settings["force_sub_channels"]=chs
                b=settings.get("force_sub_buttons",{}); b.pop(ch,None); settings["force_sub_buttons"]=b; save_settings()
                await msg.edit_text(f"✅ {ch}")
            else: await msg.edit_text("⚠️ تعذّر تنفيذ الطلب\nراجع البيانات المطلوبة وحاول مجدداً.")
            await callback.answer("✅"); return
        if data=="admin_set_sub_message":
            await msg.delete(); await msg.reply_text("📝 إرسال نص الرسالة الجديدة\nأرسل النص الذي تريد حفظه.\n\nللإلغاء أرسل /cancel")
            user_data[uid]={'awaiting_sub_message':True}; await callback.answer("📝"); return
        if data=="admin_set_sub_image":
            await msg.delete(); await msg.reply_text("🖼️ إرسال صورة الآن\nأرسل الصورة كصورة داخل تيليجرام حتى يتم حفظها في إعدادات البوت.\n\nللإلغاء أرسل /cancel")
            user_data[uid]={'awaiting_sub_image':True}; await callback.answer("🖼️"); return
        if data=="admin_add_bdf":
            await msg.delete(); await msg.reply_text("🖼️ إرسال صورة الآن\nأرسل الصورة كصورة داخل تيليجرام حتى يتم حفظها في إعدادات البوت.\n\nللإلغاء أرسل /cancel")
            user_data[uid]={'awaiting_bdf':True}; await callback.answer("🖼️"); return
        if data=="admin_del_bdf":
            settings["bdf_image"]=None; save_settings(); await msg.edit_text("🖼️ تم حذف صورة BDF بنجاح."); await callback.answer("✅"); return
        if data=="admin_set_welcome_image":
            await msg.delete(); await msg.reply_text("🖼️ إرسال صورة الآن\nأرسل الصورة كصورة داخل تيليجرام حتى يتم حفظها في إعدادات البوت.\n\nللإلغاء أرسل /cancel")
            user_data[uid]={'awaiting_welcome_image':True}; await callback.answer("🖼️"); return
        if data=="admin_del_welcome_image":
            settings["welcome_image"]=None; save_settings(); await msg.edit_text("👋 تم حذف صورة الترحيب بنجاح."); await callback.answer("✅"); return
        if data=="admin_set_favorites_image":
            await msg.delete(); await msg.reply_text("🖼️ إرسال صورة الآن\nأرسل الصورة كصورة داخل تيليجرام حتى يتم حفظها في إعدادات البوت.\n\nللإلغاء أرسل /cancel")
            user_data[uid]={'awaiting_favorites_image':True}; await callback.answer("🖼️"); return
        if data=="admin_del_favorites_image":
            settings["favorites_image"]=None; save_settings(); await msg.edit_text("⭐ تم حذف صورة المفضلة بنجاح."); await callback.answer("✅"); return
        if data=="admin_set_results_image":
            await msg.delete(); await msg.reply_text("🖼️ إرسال صورة الآن\nأرسل الصورة كصورة داخل تيليجرام حتى يتم حفظها في إعدادات البوت.\n\nللإلغاء أرسل /cancel")
            user_data[uid]={'awaiting_results_image':True}; await callback.answer("🖼️"); return
        if data=="admin_del_results_image":
            settings["results_image"]=None; save_settings(); await msg.edit_text("🔍 تم حذف صورة النتائج بنجاح."); await callback.answer("✅"); return
        if data=="admin_set_sources_image":
            await msg.delete(); await msg.reply_text("🖼️ إرسال صورة الآن\nأرسل الصورة كصورة داخل تيليجرام حتى يتم حفظها في إعدادات البوت.\n\nللإلغاء أرسل /cancel")
            user_data[uid]={'awaiting_sources_image':True}; await callback.answer("🖼️"); return
        if data=="admin_del_sources_image":
            settings["sources_image"]=None; save_settings(); await msg.edit_text("📚 تم حذف صورة المصادر بنجاح."); await callback.answer("✅"); return
        if data=="admin_del_sub_image":
            settings["force_sub_image"]=None; save_settings(); await msg.edit_text("📢 تم حذف صورة الاشتراك الإجباري بنجاح."); await callback.answer("✅"); return
        if data=="admin_set_welcome":
            await msg.delete(); await msg.reply_text("📝 إرسال نص الرسالة الجديدة\nأرسل النص الذي تريد حفظه.\n\nللإلغاء أرسل /cancel")
            user_data[uid]={'awaiting_welcome':True}; await callback.answer("📝"); return
        if data=="admin_del_welcome":
            settings["welcome_message"]=DEFAULTS["welcome_message"]; save_settings(); await msg.edit_text("👋 تمت استعادة رسالة الترحيب الافتراضية."); await callback.answer("✅"); return
        if data=="admin_cleanup":
            r=cleanup_empty_favorites(); await msg.edit_text(f"🧹 اكتمل تنظيف قاعدة المفضلات\nتمت إزالة {r} من السجلات الفارغة."); await callback.answer("✅"); return

    await callback.answer("⚠️", show_alert=True)

# ============ Text Handler ============
@app.on_message(filters.private & filters.text & ~filters.command(["admin","start","search","check","cancel"]))
async def handle_all_text(client,message):
    uid=message.from_user.id
    if settings.get("maintenance_mode", False) and not is_admin_any(uid): return

    if user_data.get(uid, {}).pop("awaiting_search_query", False):
        query = (message.text or "").strip()
        if not query:
            user_data.setdefault(uid, {})["awaiting_search_query"] = True
            await message.reply_text(translate_ui_text(uid, "⚠️ أرسل اسم مانجا صحيحاً للبحث."))
            return
        await search_cmd(client, message, query_override=query)
        return

    reply_target = user_data.get(uid, {}).get("awaiting_complaint_reply")
    if reply_target is not None:
        reply_text = (message.text or "").strip()
        if not reply_text:
            await message.reply_text("⚠️ أرسل نص الرد.")
            return
        try:
            await client.send_message(
                chat_id=int(reply_target),
                text=f"📩 رد من إدارة Manga Virus:\n\n{reply_text}",
                parse_mode=None
            )
        except Exception as e:
            await message.reply_text(f"❌ تعذر إرسال الرد إلى المستخدم {reply_target}.\nالسبب: {str(e)[:250]}\n\nيمكنك المحاولة مجدداً أو إرسال /cancel للإلغاء.")
            return
        user_data.pop(uid, None)
        await message.reply_text(f"✅ تم إرسال ردك إلى المستخدم {reply_target}.")
        return

    if user_data.get(uid,{}).get("awaiting_complaint"):
        text = (message.text or "").strip()
        if len(text) < 3:
            await message.reply_text(translate_ui_text(uid, "⚠️ نص الشكوى قصير جداً\nاكتب تفاصيل أكثر (3 أحرف على الأقل) حتى نتمكن من فهم المشكلة."))
            return
        user_data.pop(uid, None)
        first_name = message.from_user.first_name or "بدون اسم"
        username = f"@{message.from_user.username}" if message.from_user.username else "بدون يوزر"
        complaint_text = (
            f"📩 شكوى جديدة | Manga Virus\n\n"
            f"👤 {first_name} ({username})\n"
            f"🆔 {uid}\n\n"
            f"💬 {text}"
        )
        reply_kb = InlineKeyboardMarkup([[
            InlineKeyboardButton("↩️ رد على الشكوى", callback_data=f"complaint_reply_{uid}")
        ]])
        admin_ids = list(dict.fromkeys([OWNER_ID] + get_all_added_admins()))
        delivered = 0
        for admin_id in admin_ids:
            try:
                await client.send_message(
                    int(admin_id), complaint_text, reply_markup=reply_kb, parse_mode=None
                )
                delivered += 1
            except Exception as exc:
                print(f"Complaint delivery failed for admin {admin_id}, user {uid}: {exc}", flush=True)
        if delivered:
            await message.reply_text(translate_ui_text(uid, "✅ تم الإرسال"))
        else:
            await message.reply_text("❌ تعذر إرسال الشكوى للإدارة حالياً. حاول مرة أخرى لاحقاً.")
        return

    if user_data.get(uid, {}).get('awaiting_merge_range'):
        m = re.match(r'^\s*(\d+(?:\.\d+)?)\s*[-–]\s*(\d+(?:\.\d+)?)$', (message.text or '').strip())
        if not m: await message.reply_text(translate_ui_text(uid,"🔢 صيغة نطاق الفصول غير صحيحة.\nأرسل رقم البداية ثم شرطة ثم رقم النهاية، مثال: 1-10.")); return
        start_num, end_num = float(m.group(1)), float(m.group(2))
        if start_num > end_num: start_num, end_num = end_num, start_num
        info = user_data[uid]['awaiting_merge_range']; src, ident, chs = info['src'], info['ident'], info['chapters']
        selected = list(info.get("selected_chapters") or [])
        if not selected:
            for ch in chs:
                num = None
                try:
                    raw_num = str(ch.get("number") or ch.get("num_str") or ch.get("display_text") or ch.get("title") or "")
                    m2 = re.search(r"(\d+(?:\.\d+)?)", raw_num)
                    if m2: num = float(m2.group(1))
                except: pass
                if num is not None and start_num <= num <= end_num: selected.append(ch)
        if not selected: await message.reply_text(translate_ui_text(uid,"📚 لم يتم العثور على فصول ضمن هذا النطاق.\nتحقق من أرقام الفصول وأرسل نطاقاً آخر.")); return
        count = len(selected); mmax = PDF_MAX_CHAPTERS
        if not info.pop("merge_method_confirmed", False):
            user_data.setdefault(uid, {})["pending_merge_reader_choice"] = {
                "src": src, "ident": ident, "all_chapters": chs,
                "selected_chapters": selected, "start_num": start_num, "end_num": end_num,
            }
            kb = InlineKeyboardMarkup([
                [InlineKeyboardButton("🔵 📄 ملف PDF مدمج", callback_data="mergepdf_confirm")],
                [InlineKeyboardButton("🟢 📖 قراءة مباشرة", callback_data="mergeread_confirm")],
            ])
            await message.reply_text(
                f"📚 تم تحديد {count} فصل ({start_num:g} → {end_num:g}).\nاختَر طريقة المتابعة:",
                reply_markup=kb,
            )
            return
        if count > mmax: await message.reply_text(translate_ui_text(uid,f"📄 عدد الفصول يتجاوز الحد المسموح.\nطلبت {count} فصلاً، والحد الأقصى لهذا الملف {mmax} فصول.")); return
        remaining = get_merge_remaining(uid)
        if remaining < count: await message.reply_text(translate_ui_text(uid,f"💳 رصيد الدمج غير كافٍ.\nالمطلوب: {count} فصل.\nالمتاح: {int(remaining)} فصل.\nيمكنك تجديد الرصيد عند موعد التجديد أو الحصول على مكافآت دمج.")); return
        if not settings.get("allow_parallel_downloads", False):
            if is_downloading(uid) or not try_lock_download(uid): await message.reply_text(translate_ui_text(uid,"⏳ يوجد تحميل آخر قيد التنفيذ.\nانتظر حتى يكتمل ثم حاول مجدداً.")); return
        locked = not settings.get("allow_parallel_downloads", False)
        try:
            success, rem = try_deduct_merge(uid, count)
            if not success: await message.reply_text(translate_ui_text(uid,"❌ تعذّر بدء تحميل الفصل.\nلم يتم خصم الرصيد؛ حاول مرة أخرى بعد قليل.")); return
            user_data[uid].pop('awaiting_merge_range', None)
            title = user_data[uid].get('title', 'مانجا')
            lm = await message.reply_text(translate_ui_text(uid,f"🧩 بدأ تجهيز ملف دمج الفصول\n📚 النطاق: {start_num:g} → {end_num:g}\n🔢 عدد الفصول: {count}\n⏳ يرجى الانتظار..."))
            total_images = 0
            api = await asyncio.to_thread(get_source,src)

            # Extract two chapters concurrently and stream completed chapters
            # to the PDF downloader in their original order.
            progress = {"done": 0, "ok": 0, "images": 0}
            extraction_failures = []
            extraction_errors = [None] * count
            extracted_groups = [None] * count
            extraction_events = [asyncio.Event() for _ in range(count)]
            extraction_sem = asyncio.Semaphore(2)
            progress_lock = asyncio.Lock()

            await lm.edit_text(
                translate_ui_text(uid, f"🧩 استخراج الفصول\n📚 المكتمل: 0/{count}\n✅ الناجح: 0\n🖼️ الصور المستخرجة: 0")
            )

            async def extract_merge_chapter(index, chapter):
                chapter_label = str(
                    chapter.get("display_text") or chapter.get("number")
                    or chapter.get("title") or index + 1
                ) if isinstance(chapter, dict) else str(index + 1)
                try:
                    async with extraction_sem:
                        urls = await api.get_chapter_images_async(chapter)
                    if not urls:
                        raise RuntimeError("تعذر تحميل صور الفصل حالياً")
                    extracted_groups[index] = urls
                except Exception as exc:
                    extraction_errors[index] = str(exc)
                    extraction_failures.append((chapter_label, str(exc)))
                    print(
                        f"[Merge extraction] FAILED user={uid} chapter={chapter_label} "
                        f"error={type(exc).__name__}: {exc}",
                        flush=True,
                    )
                finally:
                    extraction_events[index].set()
                    async with progress_lock:
                        progress["done"] += 1
                        if extracted_groups[index]:
                            progress["ok"] += 1
                            progress["images"] += len(extracted_groups[index])
                        try:
                            await lm.edit_text(
                                translate_ui_text(
                                    uid,
                                    f"🧩 استخراج الفصول\n📚 المكتمل: {progress['done']}/{count}"
                                    f"\n✅ الناجح: {progress['ok']}\n🖼️ الصور المستخرجة: {progress['images']}"
                                )
                            )
                        except Exception:
                            pass

            extraction_tasks = [
                asyncio.create_task(extract_merge_chapter(index, chapter))
                for index, chapter in enumerate(selected)
            ]

            async def ordered_chapter_groups():
                """Yield each extracted chapter as soon as its turn is ready."""
                try:
                    for index in range(count):
                        await extraction_events[index].wait()
                        group = extracted_groups[index]
                        if not group:
                            reason = extraction_errors[index] or "لم يتم استخراج روابط الصور"
                            raise RuntimeError(
                                f"فشل استخراج الفصل {index + 1}: {reason}"
                            )
                        yield group
                    await asyncio.gather(*extraction_tasks)
                finally:
                    for task in extraction_tasks:
                        if not task.done():
                            task.cancel()
                    await asyncio.gather(*extraction_tasks, return_exceptions=True)
            # Show the download progress bar immediately, before the first
            # extracted chapter reaches the image downloader.
            await lm.edit_text(
                translate_ui_text(
                    uid,
                    "🧩 تجهيز ملف الفصول المدمجة\n"
                    "⏳ بانتظار بدء تنزيل صور الفصل الأول...\n\n"
                    "▱▱▱▱▱▱▱▱▱▱ 0%"
                    f"\n🔎 استخراج الفصول: {progress['done']}/{count}"
                    "\n📚 الفصول التي اكتمل تنزيلها: 0/" + str(count)
                )
            )

            async def update_merge_download_progress(current, total, completed):
                percent = min(100, int(completed * 100 / max(1, total)))
                filled = min(10, percent // 10)
                bar = "▰" * filled + "▱" * (10 - filled)
                if completed >= total:
                    status = "✅ اكتمل تنزيل جميع الفصول"
                else:
                    status = f"⬇️ جاري تنزيل صور الفصل {current} من {total}"
                try:
                    async with progress_lock:
                        await lm.edit_text(
                            translate_ui_text(
                                uid,
                                f"🧩 تجهيز ملف الفصول المدمجة\n{status}\n\n{bar} {percent}%"
                                f"\n🔎 استخراج الفصول: {progress['done']}/{count}"
                                f"\n📚 الفصول التي اكتمل تنزيلها: {completed}/{total}"
                            )
                        )
                except Exception:
                    pass

            # Image downloads start as soon as the next chapter's URLs are ready,
            # while the following chapters continue extracting in the background.
            pipeline_error = None
            try:
                buf = await download_images_parallel(
                    ordered_chapter_groups(), client=client, concurrency=4,
                    progress_callback=update_merge_download_progress,
                    expected_chapters=count,
                )
                total_images = progress["images"]
            except Exception as pdf_error:
                pipeline_error = str(pdf_error)
                total_images = progress["images"]
                buf = None
            if not buf:
                refund_merge(uid, count)
                detail = ("\n" + pipeline_error[:180]) if pipeline_error else ""
                await lm.edit_text(
                    translate_ui_text(
                        uid,
                        "❌ فشل تجهيز ملف دمج الفصول.\nتمت إعادة الرصيد إلى حسابك."
                        + detail
                    ),
                    parse_mode=None,
                )
                return
            await lm.edit_text(
                translate_ui_text(uid,"📤 يتم إرسال الملف إلى تيليجرام...\n\n") +
                translate_ui_text(uid,"⚡ نسبة الإنجاز: 0%\n") +
                translate_ui_text(uid,f"📦 الحجم المرسل: 0.0 MB من {buf.getbuffer().nbytes / (1024 * 1024):.1f} MB")
            )
            safe_title = re.sub(r"_+", " ", re.sub(r'[\\/:*?"<>|]', '', title)).strip()[:50] or "manga"
            try:
                selected_positions = [i for i, chapter in enumerate(chs) if chapter in selected]
                user_data[uid]["pdf_merge_context"] = {
                    "source": src,
                    "start_num": start_num,
                    "end_num": end_num,
                    "last_index": max(selected_positions) if selected_positions else -1,
                }
                merge_markup = build_merged_pdf_navigation(src)
                await send_pdf_direct(chat_id=message.chat.id, document=buf, file_name=f"Merge {start_num:g}-{end_num:g} - {safe_title}.pdf",
                    caption=f"🧩 ملف مدمج\n\n📚 <blockquote>{html.escape(str(title or ''))}</blockquote>\n📖 {start_num:g} → {end_num:g}\n📄 {total_images}", progress_message=lm, reply_markup=merge_markup)
                increment_download_count(uid, chapter_count=len(selected))
            except Exception as upload_error:
                refund_merge(uid, count)
                print(f"[MTProto upload] {type(upload_error).__name__}: {upload_error}", flush=True)
                await lm.edit_text(
                    "❌ تعذّر رفع ملف PDF إلى تيليجرام.\n"
                    "تم إرجاع رصيد الدمج إلى حسابك؛ حاول مرة أخرى لاحقاً."
                )
                return
            finally:
                try: buf.close()
                except Exception: pass
                del buf
                gc.collect()
            try: await lm.delete()
            except: pass
        finally:
            if locked: unlock_download(uid)
        return

    gs = user_data.get(uid, {}).get("gift_link_step")
    if gs:
        try:
            val = int(message.text.strip())
            if val < 0: raise ValueError
        except: await message.reply_text("🔢 المدخل غير صحيح\nأرسل رقماً صحيحاً فقط، ثم حاول مجدداً."); return
        if gs == "single":
            user_data[uid]["gift_link_single"] = val; user_data[uid]["gift_link_step"] = "merge"
            await message.reply_text(f"✅ فردي: {val}\n\n🧩 المدمجة؟\n(0 للتخطي)\n\n/cancel"); return
        if gs == "merge":
            user_data[uid]["gift_link_merge"] = val; user_data[uid]["gift_link_step"] = "max"
            await message.reply_text(f"✅ دمج: {val}\n\n👥 الحد الأقصى؟\n(>0)\n\n/cancel"); return
        if gs == "max":
            if val <= 0: await message.reply_text("👥 عدد المستخدمين يجب أن يكون أكبر من صفر. أرسل رقماً موجباً."); return
            user_data[uid]["gift_link_max"] = val; user_data[uid]["gift_link_step"] = "expiry"
            await message.reply_text(f"✅ {val}\n\n⏰ الوحدة:", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⏰ ساعة", callback_data="gift_expiry_hours"), InlineKeyboardButton("⏱️ دقيقة", callback_data="gift_expiry_minutes")],[InlineKeyboardButton("❌ إغلاق", callback_data="close_list")]])); return
        if gs == "expiry_value":
            if val <= 0: await message.reply_text("⏳ مدة صلاحية الرابط يجب أن تكون أكبر من صفر. أرسل قيمة موجبة."); return
            unit = user_data[uid].get("gift_expiry_unit", "hours"); seconds = val * 3600 if unit == "hours" else val * 60
            expires_at = time.time() + seconds
            single = user_data[uid]["gift_link_single"]; merge = user_data[uid]["gift_link_merge"]; max_users = user_data[uid]["gift_link_max"]
            code = create_gift_link(single, merge, max_users, expires_at, uid)
            bot = BOT_USERNAME or "bot"; link = f"https://t.me/{bot}?start=gift_{code}"
            unit_name = "ساعة" if unit == "hours" else "دقيقة"
            await message.reply_text(
                f"✅ تم إنشاء الرابط\n\n🔗 {link}\n\n📖 {single}\n🧩 {merge}\n👥 {max_users}\n⏰ {val} {unit_name}",
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("📤 مشاركة", url=f"https://t.me/share/url?url={quote(link)}&text={quote('🎁 هدية!')}")],[InlineKeyboardButton("⚙️ إدارة", callback_data=f"admin_gift_manage_{code}")],[InlineKeyboardButton("❌ إغلاق", callback_data="close_list")]]))
            user_data.pop(uid, None); return

    if user_data.get(uid, {}).get("awaiting_gift_allowed_users"):
        code = user_data[uid]["awaiting_gift_allowed_users"]; ids = []
        for tok in re.split(r'[\s,]+', message.text.strip()):
            if not tok: continue
            try:
                if tok.startswith("@"): continue
                user_id = int(tok)
                if user_id > 0: ids.append(user_id)
            except: pass
        if not ids: await message.reply_text("⚠️ لم أتعرف على أي مستخدم.\nأرسل آيديات تيليجرام الرقمية فقط، مفصولة بمسافة أو فاصلة."); return
        set_gift_allowed_users(code, ids); user_data.pop(uid, None)
        await message.reply_text(f"✅ {len(ids)} مستخدم", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⚙️", callback_data=f"admin_gift_manage_{code}")],[InlineKeyboardButton("❌", callback_data="close_list")]])); return
    if user_data.get(uid, {}).get("awaiting_gift_channel"):
        code = user_data[uid]["awaiting_gift_channel"]; ch = message.text.strip()
        if not (ch.startswith("@") or ch.startswith("-100")): await message.reply_text("📢 معرّف القناة غير صحيح.\nأرسل @username أو آيدي القناة الذي يبدأ بـ -100."); return
        try:
            await client.get_chat(ch); test = await client.send_message(ch, "✅"); await client.delete_messages(ch, test.message_id)
        except Exception as e: await message.reply_text(f"❌ {e}"); return
        set_gift_channel(code, ch); user_data.pop(uid, None)
        await message.reply_text(f"✅ {ch}", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⚙️", callback_data=f"admin_gift_manage_{code}")],[InlineKeyboardButton("❌", callback_data="close_list")]])); return
    if user_data.get(uid, {}).get("awaiting_gift_post_interval"):
        code = user_data[uid]["awaiting_gift_post_interval"]
        try:
            h = int(message.text.strip())
            if h < 1 or h > 24: raise ValueError
        except: await message.reply_text("⏰ الفترة غير صحيحة. أرسل عدداً من 1 إلى 24 ساعة."); return
        set_gift_interval(code, h); user_data.pop(uid, None)
        await message.reply_text(f"✅ كل {h} ساعة", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⚙️", callback_data=f"admin_gift_manage_{code}")],[InlineKeyboardButton("❌", callback_data="close_list")]])); return

    if not is_admin_any(uid): return

    if user_data.get(uid, {}).get("awaiting_custom_post_name"):
        name = (message.text or "").strip()
        if not name or len(name) > 40:
            await message.reply_text("⚠️ أرسل اسماً من 1 إلى 40 حرفاً.")
            return
        user_data[uid] = {"awaiting_custom_post_link": name}
        await message.reply_text(
            "🔗 أرسل رابط منشور القناة الذي تريد عرضه عند ضغط الزر.\n"
            "مثال: https://t.me/channelname/123\n\nللإلغاء أرسل /cancel"
        )
        return
    if user_data.get(uid, {}).get("awaiting_custom_post_link"):
        name = str(user_data[uid]["awaiting_custom_post_link"])
        link = (message.text or "").strip()
        if not _parse_telegram_post_link(link):
            await message.reply_text(
                "⚠️ الرابط غير صحيح. أرسل رابط منشور تيليجرام مثل:\n"
                "https://t.me/channelname/123 أو https://t.me/c/123456789/123"
            )
            return
        items = settings.get("custom_post_buttons", [])
        if not isinstance(items, list):
            items = []
        if len(items) >= 10:
            user_data.pop(uid, None)
            await message.reply_text("⚠️ وصلت إلى الحد الأقصى: 10 أزرار منشورات.")
            return
        items.append({
            "id": secrets.token_hex(4),
            "name": name,
            "link": link,
        })
        settings["custom_post_buttons"] = items
        save_settings()
        user_data.pop(uid, None)
        await message.reply_text(
            f"✅ تم حفظ زر «{name}».\n"
            "سيظهر للمستخدمين في القائمة الرئيسية فوق زر اللغة."
        )
        return
    if user_data.get(uid,{}).get("awaiting_app_message_link"):
        link = message.text.strip()
        if not _parse_telegram_post_link(link):
            await message.reply_text(
                "⚠️ الرابط غير صحيح. أرسل رابط منشور تيليجرام مثل:\n"
                "https://t.me/MangaVirus2/159 أو https://t.me/c/123456789/159"
            )
            return
        settings["app_message_link"] = link
        save_settings()
        user_data.pop(uid, None)
        await message.reply_text(
            "✅ تم حفظ رابط تطبيق البوت. سيظهر زر «📲 تطبيق بوت» في القائمة الرئيسية."
        )
        return
    if user_data.get(uid,{}).get("awaiting_tutorial_video_url"):
        link = message.text.strip()
        if not re.match(r"^https?://\S+$", link, re.IGNORECASE):
            await message.reply_text("⚠️ أرسل رابطاً صحيحاً يبدأ بـ https:// أو http://.")
            return
        settings["tutorial_video_url"] = link
        save_settings()
        user_data.pop(uid, None)
        await message.reply_text(
            "✅ تم حفظ رابط الفيديو التعليمي. سيظهر زر «🎬 آخر فيديو تعليمي» في القائمة الرئيسية."
        )
        return

    if user_data.get(uid,{}).get("awaiting_merge_limit"):
        try:
            v=int(message.text.strip())
            if v<2: await message.reply_text("🧩 حد الدمج يجب أن يكون 2 على الأقل. أرسل قيمة أكبر أو تساوي 2."); return
            settings["merge_daily_limit"]=v; save_settings(); user_data.pop(uid,None)
            await message.reply_text(f"✅ {v}")
        except: await message.reply_text("🔢 قيمة حد الدمج غير صالحة. أرسل رقماً صحيحاً لا يقل عن 2.")
        return
    if user_data.get(uid,{}).get("awaiting_merge_max"):
        try:
            v=int(message.text.strip())
            if v<2 or v>PDF_MAX_CHAPTERS:
                await message.reply_text("⚠️ الحد المسموح من 2 إلى 10"); return
            settings["merge_max_per_file"]=v; save_settings(); user_data.pop(uid,None)
            await message.reply_text(f"✅ الحد لكل ملف: {v}")
        except: await message.reply_text("🔢 قيمة حد الفصول في الملف غير صالحة. أرسل رقماً ضمن الحد المسموح.")
        return
    if user_data.get(uid,{}).get("awaiting_daily_amount"):
        try:
            v=int(message.text.strip())
            if v<=0: raise ValueError
            settings["daily_reward_amount"]=v; save_settings(); user_data.pop(uid,None)
            await message.reply_text(f"✅ {v}")
        except: await message.reply_text("🔢 عدد الفصول اليومي غير صالح. أرسل رقماً أكبر من صفر.")
        return
    if user_data.get(uid,{}).get("awaiting_ref_single_amount"):
        try: settings["referral_bonus_single"]=int(message.text.strip()); save_settings(); user_data.pop(uid,None); await message.reply_text("🔗 تم تحديث مكافأة الإحالة للفصول الفردية بنجاح.")
        except: await message.reply_text("🔢 قيمة مكافأة الإحالة الفردية غير صحيحة. أرسل رقماً صحيحاً.")
        return
    if user_data.get(uid,{}).get("awaiting_ref_merge_amount"):
        try: settings["referral_bonus_merge"]=int(message.text.strip()); save_settings(); user_data.pop(uid,None); await message.reply_text("🧩 تم تحديث مكافأة الإحالة للفصول المدمجة بنجاح.")
        except: await message.reply_text("🔢 قيمة مكافأة الإحالة للدمج غير صحيحة. أرسل رقماً صحيحاً.")
        return
    if user_data.get(uid,{}).get("awaiting_merge_gift_one_id"):
        t=message.text.strip(); tid=None
        try: tid=int(t)
        except: await message.reply_text("👤 لم أتمكن من العثور على المستخدم. أرسل آيدي تيليجرام الرقمي فقط."); return
        user_data[uid]={"awaiting_merge_gift_one_amount":tid}; await message.reply_text(f"👤 تم تحديد المستخدم {tid}\n🎁 أرسل عدد فصول الدمج التي تريد إضافتها له:"); return
    if user_data.get(uid,{}).get("awaiting_merge_gift_one_amount"):
        try: a=int(message.text.strip())
        except: await message.reply_text("🔢 عدد فصول الدمج غير صالح. أرسل رقماً صحيحاً."); return
        tid=user_data[uid]["awaiting_merge_gift_one_amount"]; add_merge_bonus(tid,a)
        await message.reply_text(f"🧩 تمت إضافة {a} من فصول الدمج إلى المستخدم {tid}.")
        try: await client.send_message(tid,f"🧩 +{a} دمج")
        except: pass
        user_data.pop(uid,None); return
    if user_data.get(uid,{}).get("awaiting_merge_gift_all"):
        try: a=int(message.text.strip())
        except: await message.reply_text("🔢 عدد الهدية غير صالح. أرسل رقماً صحيحاً."); return
        await message.reply_text(f"🎁 جارٍ توزيع {a} من فصول الدمج على جميع المستخدمين...\nيرجى الانتظار حتى تظهر نتيجة الإرسال.")
        s=f=0
        for u in get_all_user_ids():
            try:
                add_merge_bonus(u,a)
                try: await client.send_message(u,f"🧩 +{a} دمج"); s+=1
                except: f+=1
                await asyncio.sleep(0.05)
            except: f+=1
        user_data.pop(uid,None); await message.reply_text(f"🎉 اكتمل توزيع هدية الدمج\n✅ وصل إلى: {s} مستخدم\n❌ تعذّر الإرسال إلى: {f} مستخدم"); return
    if user_data.get(uid,{}).get('awaiting_broadcast'):
        t=message.text; await message.reply_text("📢 بدأ إرسال الإعلان إلى المستخدمين.\nسأعرض لك عدد الرسائل الناجحة والفاشلة بعد الانتهاء.")
        s=f=0
        for u in get_all_user_ids():
            try: await client.send_message(u,f"📢 إعلان\n\n{t}"); s+=1; await asyncio.sleep(0.05)
            except: f+=1
        user_data.pop(uid,None); await message.reply_text(f"📢 اكتمل إرسال الإعلان\n✅ تم الإرسال إلى: {s} مستخدم\n❌ تعذّر الإرسال إلى: {f} مستخدم"); return
    for k in ['awaiting_bdf','awaiting_welcome_image','awaiting_favorites_image','awaiting_results_image','awaiting_sources_image','awaiting_sub_image']:
        if user_data.get(uid,{}).get(k): await message.reply_text("🖼️ مطلوب إرسال صورة\nأرسل الصورة كصورة داخل تيليجرام، وليس كنص.\n\nللإلغاء أرسل /cancel"); return
    if user_data.get(uid,{}).get('awaiting_welcome'):
        settings["welcome_message"]=message.text; save_settings(); user_data.pop(uid,None); await message.reply_text("👋 تم حفظ رسالة الترحيب الجديدة بنجاح."); return
    if user_data.get(uid,{}).get('awaiting_sub_channel_add'):
        ch=message.text.strip(); ch=ch[1:] if ch.startswith("@") else ch; c2="@"+ch
        chs=settings.get("force_sub_channels",[])
        if c2 not in chs: chs.append(c2); settings["force_sub_channels"]=chs; save_settings()
        user_data.pop(uid,None); await message.reply_text(f"📢 تمت إضافة قناة الاشتراك الإجباري {c2} بنجاح."); return
    if user_data.get(uid,{}).get("awaiting_sub_btn_name"):
        ch=user_data[uid]["awaiting_sub_btn_name"]; b=settings.get("force_sub_buttons",{}); b[ch]=message.text.strip()
        settings["force_sub_buttons"]=b; save_settings(); user_data.pop(uid,None); await message.reply_text("🔘 تم تحديث اسم زر الاشتراك بنجاح."); return
    if user_data.get(uid,{}).get('awaiting_sub_message'):
        settings["force_sub_message"]=message.text; save_settings(); user_data.pop(uid,None); await message.reply_text("📢 تم حفظ رسالة الاشتراك الإجباري بنجاح."); return
    if user_data.get(uid,{}).get("awaiting_single_caption"):
        txt=message.text
        if "{chapter}" not in txt and "{title}" not in txt: await message.reply_text("⚠️ {chapter}/{title}"); return
        settings["single_caption"]=make_quote(txt); save_settings(); user_data.pop(uid,None); await message.reply_text("📄 تم حفظ وصف ملف الفصل الجديد."); return
    if user_data.get(uid,{}).get("awaiting_reward_amount"):
        try: settings["daily_reward_amount"]=int(message.text.strip()); save_settings(); user_data.pop(uid,None); await message.reply_text("💰 تم تحديث مكافأة الفصول اليومية بنجاح.")
        except: await message.reply_text("🔢 قيمة المكافأة اليومية غير صحيحة. أرسل رقماً صحيحاً.")
        return
    if user_data.get(uid,{}).get("awaiting_reward_interval"):
        try:
            h=int(message.text.strip()); settings["daily_reward_interval"]=h*3600; save_settings(); user_data.pop(uid,None)
            await message.reply_text(f"✅ {h} ساعة")
        except: await message.reply_text("⏰ مدة التجديد غير صحيحة. أرسل عدد ساعات صحيحاً.")
        return
    if user_data.get(uid,{}).get("awaiting_gift_all"):
        try: a=int(message.text.strip())
        except: await message.reply_text("🔢 عدد الفصول المجانية غير صالح. أرسل رقماً صحيحاً."); return
        await message.reply_text(f"🎁 جارٍ توزيع {a} من الفصول المجانية على المستخدمين...\nيرجى الانتظار حتى يكتمل التوزيع.")
        s=f=0
        for u in get_all_user_ids():
            try:
                add_bonus(u,a)
                try: await client.send_message(u,f"🎁 +{a}"); s+=1
                except: f+=1
                await asyncio.sleep(0.05)
            except: f+=1
        user_data.pop(uid,None); await message.reply_text(f"🎁 اكتمل توزيع الفصول المجانية\n✅ وصل إلى: {s} مستخدم\n❌ تعذّر الإرسال إلى: {f} مستخدم"); return
    if user_data.get(uid,{}).get("awaiting_gift_one_id"):
        t=message.text.strip(); tid=None
        try: tid=int(t)
        except: await message.reply_text("👤 لم أتمكن من العثور على المستخدم. أرسل آيدي تيليجرام الرقمي فقط."); return
        user_data[uid]={"awaiting_gift_one_amount":tid}; await message.reply_text(f"👤 تم تحديد المستخدم {tid}\n🎁 أرسل عدد الفصول المجانية التي تريد إضافتها له:"); return
    if user_data.get(uid,{}).get("awaiting_gift_one_amount"):
        try: a=int(message.text.strip())
        except: await message.reply_text("🔢 عدد الفصول المجانية غير صالح. أرسل رقماً صحيحاً."); return
        tid=user_data[uid]["awaiting_gift_one_amount"]; add_bonus(tid,a)
        await message.reply_text(f"🎁 تمت إضافة {a} من الفصول المجانية إلى المستخدم {tid}.")
        try: await client.send_message(tid,f"🎁 +{a}")
        except: pass
        user_data.pop(uid,None); return
    if user_data.get(uid,{}).get("awaiting_reset_user"):
        t=message.text.strip(); tid=None
        try: tid=int(t)
        except: await message.reply_text("👤 لم أتمكن من العثور على المستخدم. أرسل آيدي تيليجرام الرقمي فقط."); return
        reset_user_balance(tid); await message.reply_text(f"♻️ تم تصفير رصيد المستخدم {tid} بنجاح."); user_data.pop(uid,None); return
    if user_data.get(uid,{}).get("awaiting_ban_user"):
        t=message.text.strip(); tid=None
        try: tid=int(t)
        except: await message.reply_text("👤 لم أتمكن من العثور على المستخدم. أرسل آيدي تيليجرام الرقمي فقط."); return
        if tid in OWNER_IDS or tid in ADMINS: await message.reply_text("🛡️ لا يمكن حظر أدمن أو مالك البوت."); user_data.pop(uid,None); return
        if ban_user(tid): await message.reply_text(f"🚫 تم حظر المستخدم {tid} بنجاح.")
        else: await message.reply_text("⚠️ لم يتم حظر المستخدم. ربما هو محظور مسبقاً أو آيديه غير صحيح.")
        user_data.pop(uid,None); return
    if user_data.get(uid,{}).get("awaiting_unban_user"):
        t=message.text.strip(); tid=None
        try: tid=int(t)
        except: await message.reply_text("👤 لم أتمكن من العثور على المستخدم. أرسل آيدي تيليجرام الرقمي فقط."); return
        if unban_user(tid): await message.reply_text(f"🔓 تم رفع الحظر عن المستخدم {tid} بنجاح.")
        else: await message.reply_text("⚠️ لم يتم رفع الحظر. تأكد من أن المستخدم موجود في قائمة المحظورين.")
        user_data.pop(uid,None); return
    if user_data.get(uid,{}).get("awaiting_add_admin"):
        t=message.text.strip(); tid=None
        try: tid=int(t)
        except: await message.reply_text("👤 لم أتمكن من العثور على المستخدم. أرسل آيدي تيليجرام الرقمي فقط."); return
        ok,m=add_added_admin(tid)
        if ok:
            await message.reply_text(f"👮 تمت إضافة المستخدم {tid} كمشرف بنجاح.")
            try: await client.send_message(tid,"👮 تمت إضافتك إلى فريق إدارة البوت.\nيمكنك استخدام /admin لعرض لوحة الأدمن المتاحة لك.")
            except: pass
        else: await message.reply_text(f"⚠️ تعذرت إضافة الأدمن: {m}")
        user_data.pop(uid,None); return
    if user_data.get(uid,{}).get("awaiting_bot_token"):
        parts=[p.strip() for p in message.text.strip().split("|")]
        if len(parts)!=3: await message.reply_text("🤖 صيغة إضافة البوت غير صحيحة. أرسل البيانات بهذا الترتيب:\nاسم البوت | التوكن | آيدي الهدف"); return
        bn,tk,tid_s=parts
        try: target_id=int(tid_s)
        except: await message.reply_text("🆔 آيدي الهدف غير صحيح. أرسل آيدياً رقمياً."); return
        await message.reply_text("🔎 جارٍ التحقق من توكن البوت عبر تيليجرام...\nيرجى الانتظار.")
        try:
            async with aiohttp.ClientSession() as s:
                async with s.get(f"https://api.telegram.org/bot{tk}/getMe",timeout=10) as r:
                    d=await r.json()
                    if not d.get("ok"): await message.reply_text("🤖 التوكن غير صالح أو لم يقبله تيليجرام."); user_data.pop(uid,None); return
                    ru=d["result"].get("username","?")
        except: await message.reply_text("🌐 تعذّر الاتصال بواجهة تيليجرام للتحقق من التوكن. حاول مرة أخرى."); user_data.pop(uid,None); return
        ok,m,bid=add_bot_token(tk,bn,uid,target_id=target_id)
        if ok: await message.reply_text(f"✅ @{ru}")
        else: await message.reply_text(f"⚠️ {m}")
        user_data.pop(uid,None); return
    if user_data.get(uid,{}).get("awaiting_backup_restore"):
        await message.reply_text("📦 الملف غير صالح\nأرسل نسخة احتياطية بصيغة ZIP."); return

@app.on_message(filters.photo & filters.private)
async def handle_images(client,message):
    uid=message.from_user.id
    if not is_admin_any(uid): return
    mapping={'awaiting_bdf':('bdf_image','BDF'),'awaiting_welcome_image':('welcome_image','ترحيب'),
             'awaiting_favorites_image':('favorites_image','مفضلة'),'awaiting_results_image':('results_image','نتائج'),
             'awaiting_sources_image':('sources_image','مصادر'),'awaiting_sub_image':('force_sub_image','اشتراك')}
    for key,(field,label) in mapping.items():
        if user_data.get(uid,{}).get(key):
            settings[field]=message.photo[-1].file_id; save_settings(); user_data.pop(uid,None)
            await message.reply_text(f"✅ {label}"); return

@app.on_message(filters.document & filters.private)
async def handle_documents(client,message):
    uid=message.from_user.id
    if not is_admin_any(uid): return
    fn = message.document.file_name or ""
    if not fn.lower().endswith(".zip"):
        if user_data.get(uid,{}).get("awaiting_backup_restore"): await message.reply_text("📦 صيغة الملف غير مدعومة\nيجب أن تكون النسخة الاحتياطية بامتداد ZIP.")
        return
    await message.reply_text("📥 بدأ تنزيل النسخة الاحتياطية.\nيرجى الانتظار حتى يكتمل الفحص والاستعادة.")
    try:
        tp = await message.download(); ok, r, err = restore_from_zip(tp)
        try: os.remove(tp)
        except: pass
        if ok: await message.reply_text(f"✅ {len(r)}")
        else: await message.reply_text(f"❌ {err}")
    except Exception as e: await message.reply_text(f"❌ {e}")
    user_data.pop(uid, None)

async def check_new_chapters():
    """Poll saved manga and notify users when new chapters are available."""
    for uid in get_all_user_ids():
        if not is_notifications_enabled(uid):
            continue

        for fav in get_fav_items(uid):
            if not fav.get("notify", True):
                continue

            try:
                source = fav.get("source")
                manga_url = fav.get("manga_url") or fav.get("identifier")
                api = await asyncio.to_thread(get_source, source)
                info = await asyncio.to_thread(api.get_details, manga_url)
                chapters = (info or {}).get("chapters") or []
                if not chapters:
                    continue

                newest = chapters[0]
                latest = _chapter_tracking_value(newest)
                previous = str(fav.get("last_chapter") or "")
                if not latest:
                    continue

                # First successful check establishes a baseline without a false alert.
                if not previous or previous == "0":
                    set_fav_last_chapter(uid, fav["identifier"], source, latest)
                    continue

                if latest == previous:
                    continue

                chapter_title = _chapter_display_value(newest)
                chapter_url = newest.get("url") if isinstance(newest, dict) else None
                notification = (
                    "🆕 فصل جديد متوفر!\n\n"
                    + "📚 " + str(fav.get("title") or "مانجا") + "\n"
                    + "📖 " + chapter_title
                )
                if chapter_url:
                    notification += "\n🔗 " + str(chapter_url)

                # Advance the saved chapter only after Telegram confirms delivery.
                await app.send_message(uid, notification, disable_web_page_preview=True)
                set_fav_last_chapter(uid, fav["identifier"], source, latest)

            except Exception:
                # Keep the previous checkpoint so a failed fetch/send is retried next cycle.
                continue

async def periodic_check():
    while True:
        await asyncio.sleep(CHECK_INTERVAL)
        await check_new_chapters()

if __name__ == "__main__":
    async def _bootstrap():
        global BOT_USERNAME
        background_tasks = []
        started = False
        loop = asyncio.get_running_loop()
        stop_event = asyncio.Event()
        installed_signals = []

        def request_shutdown():
            stop_event.set()

        try:
            # Handle Ctrl+C explicitly in the active asyncio loop.
            for sig in (signal.SIGINT, signal.SIGTERM):
                try:
                    loop.add_signal_handler(sig, request_shutdown)
                    installed_signals.append(sig)
                except (NotImplementedError, RuntimeError):
                    pass

            await _get_pixelflow_http_session()
            await app.start()
            started = True

            print("✅ Remote Manga reader service configured.", flush=True)

            me = None
            for attempt in range(1, 4):
                try:
                    me = await app.get_me()
                    break
                except Exception:
                    if attempt == 3:
                        raise
                    await asyncio.sleep(2)

            BOT_USERNAME = me.username

            background_tasks = [
                asyncio.create_task(periodic_check(), name="periodic_check"),
                asyncio.create_task(auto_backup_task(), name="auto_backup_task"),
                asyncio.create_task(latest_manga_refresh_task(), name="latest_manga_refresh_task"),
            ]

            print("✅ البوت يعمل عبر aiogram 3. لإيقافه اضغط Ctrl+C", flush=True)
            polling_task = asyncio.create_task(
                app.dispatcher.start_polling(app.bot, handle_signals=False),
                name="telegram_polling",
            )
            stop_task = asyncio.create_task(stop_event.wait(), name="shutdown_signal")
            try:
                done, _ = await asyncio.wait(
                    (polling_task, stop_task),
                    return_when=asyncio.FIRST_COMPLETED,
                )
                # Surface polling failures instead of leaving the process hanging.
                if polling_task in done:
                    await polling_task
            finally:
                for task in (polling_task, stop_task):
                    if not task.done():
                        task.cancel()
                await asyncio.gather(polling_task, stop_task, return_exceptions=True)

        finally:
            # Remove custom signal handlers before closing the event loop.
            for sig in installed_signals:
                try:
                    loop.remove_signal_handler(sig)
                except Exception:
                    pass

            # Cancel and await all background jobs before disconnecting Telegram.
            for task in background_tasks:
                if not task.done():
                    task.cancel()
            if background_tasks:
                await asyncio.gather(*background_tasks, return_exceptions=True)

            try:
                await close_pixelflow_http_session()
            except Exception:
                pass

            if started and app.is_connected:
                try:
                    await app.stop()
                except Exception:
                    pass
            try:
                await close_mtproto_uploader()
            except Exception:
                pass

    try:
        app.run(_bootstrap())
    except KeyboardInterrupt:
        # A fallback for interrupts received before the async handlers are ready.
        print("\n🛑 تم إيقاف البوت.", flush=True)
