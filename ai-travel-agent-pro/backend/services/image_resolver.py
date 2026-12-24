# 零密钥动态配图服务（Wikimedia + 本地兜底）
from __future__ import annotations

import asyncio
import hashlib
import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit, urlunsplit

import httpx

import config
from schemas import ItineraryData

try:
    from database import db as _db
except Exception:  # pragma: no cover
    _db = None

_DESTINATION_COVERS = {
    "成都": "/assets/hero-chengdu.png",
    "京都": "/assets/hero-kyoto.png",
    "青岛": "/assets/hero-qingdao.png",
    "东京": "/assets/hero-tokyo.jpg",
    "東京": "/assets/hero-tokyo.jpg",
    "Tokyo": "/assets/hero-tokyo.jpg",
    "丹麦": "/assets/hero-denmark.jpg",
    "丹麥": "/assets/hero-denmark.jpg",
    "哥本哈根": "/assets/hero-denmark.jpg",
    "Denmark": "/assets/hero-denmark.jpg",
    "Copenhagen": "/assets/hero-denmark.jpg",
}
# 预置封面素材与城市的对应关系，用于纠正历史数据中误用其他城市封面的情况
_ASSET_DESTINATIONS = {
    "/assets/hero-chengdu.png": "成都",
    "/assets/hero-kyoto.png": "京都",
    "/assets/hero-qingdao.png": "青岛",
    "/assets/hero-tokyo.jpg": "东京",
    "/assets/hero-denmark.jpg": "丹麦",
}


def _match_destination_cover(destination: str) -> Optional[str]:
    """按目的地精确或包含匹配预置封面（支持中英文别名）。"""
    dest = (destination or "").strip()
    if not dest:
        return None
    if dest in _DESTINATION_COVERS:
        return _DESTINATION_COVERS[dest]
    lowered = dest.lower()
    for key, path in _DESTINATION_COVERS.items():
        kl = key.lower()
        if kl in lowered or lowered in kl:
            return path
    return None


_CATEGORY_FALLBACK = {
    "dining": "/assets/food-sichuan.png",
    "美食": "/assets/food-sichuan.png",
    "餐饮": "/assets/food-sichuan.png",
    "accommodation": "/assets/cat-hotel.png",
    "住宿": "/assets/cat-hotel.png",
    "leisure": "/assets/cat-hotel.png",
    "休闲": "/assets/cat-hotel.png",
    "culture": "/assets/cat-culture.png",
    "文化": "/assets/cat-culture.png",
    "sightseeing": "/assets/cat-culture.png",
    "景点": "/assets/cat-culture.png",
}
_BAD_WORDS = (
    "map",
    "logo",
    "flag",
    "icon",
    "locator",
    "coat_of_arms",
    "diagram",
    "seal",
    "chart",
    "plan",
    "svg",
    "gif",
)
_ALLOWED_MIME = ("image/jpeg", "image/jpg", "image/png", "image/webp")
_IMAGE_EXT_RE = re.compile(r"\.(jpe?g|png|webp)$", re.IGNORECASE)
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_HEADERS = {"User-Agent": "AI-Travel-Agent-Pro/1.0 (educational course project)"}

# 配图请求参数与预算（放宽预算与熔断阈值，避免并发查询触发 Wikimedia 429 后整批退化为兜底图）
_HTTP_TIMEOUT = 3.0
_PER_IMAGE_TIMEOUT = 10.0
_TOTAL_BUDGET_SECONDS = 15.0
_BREAKER_THRESHOLD = 4
_HTTP_MAX_RETRIES = 2
_API_CONCURRENCY = 3
_WIKI_LIMIT = 5
_COMMONS_LIMIT = 12
_THUMB_SIZE = 1200
_MIN_DIMENSION = 240

# 英文检索词停用词：去除修饰性描述，只保留实体词
_STOP_WORDS = frozenset(
    {
        "with",
        "in",
        "at",
        "of",
        "the",
        "a",
        "an",
        "and",
        "or",
        "to",
        "for",
        "on",
        "by",
        "from",
        "near",
        "around",
        "view",
        "views",
        "night",
        "nights",
        "winter",
        "summer",
        "autumn",
        "spring",
        "illumination",
        "illuminations",
        "scenery",
        "landscape",
        "landscapes",
        "photo",
        "photos",
        "photography",
        "picture",
        "pictures",
        "image",
        "images",
        "scenic",
        "beautiful",
        "stunning",
        "travel",
        "tourism",
        "tourist",
        "guide",
        "wallpaper",
        "background",
        "hd",
        "4k",
        "sunset",
        "sunrise",
        "season",
        "seasonal",
    }
)


def _has_chinese(text: str) -> bool:
    return bool(_CJK_RE.search(text or ""))


def _strip_subtitles(text: str) -> str:
    """去除括号说明与 · / - / | 后的副标题，保留词内连字符（如 Nanzen-ji）。"""
    cleaned = re.sub(r"\([^)]*\)|（[^）]*）|\[[^\]]*\]|【[^】]*】|\{[^}]*\}", " ", text or "")
    cleaned = re.split(r"\s*[·|｜]\s*|\s+[-–—]\s+|\s*[–—]\s*", cleaned, maxsplit=1)[0]
    return re.sub(r"\s+", " ", cleaned).strip(" ,，;；:：/|·-–—")


def _sanitize_query(raw: str) -> str:
    """清洗检索词：去括号/副标题/英文停用词，英文最多保留前 3 个实词。"""
    text = _strip_subtitles((raw or "").strip())
    if not text:
        return ""
    if _has_chinese(text):
        return text
    tokens = re.findall(r"[A-Za-z0-9]+(?:[-'’&][A-Za-z0-9]+)*", text)
    kept: List[str] = []
    seen = set()
    for token in tokens:
        lowered = token.lower()
        if lowered in _STOP_WORDS or lowered in seen:
            continue
        seen.add(lowered)
        kept.append(token)
        if len(kept) >= 3:
            break
    return " ".join(kept)


def _normalize_cache_query(query: str) -> str:
    normalized = _sanitize_query(query)
    if not normalized:
        normalized = re.sub(r"\s+", " ", (query or "").strip())
    return normalized.lower()


def _destination_core(destination: str) -> str:
    dest = _strip_subtitles((destination or "").strip())
    dest = re.split(r"[,，/、]", dest, maxsplit=1)[0].strip()
    for suffix in ("特别行政区", "自治区", "自由行", "旅游", "市", "省", "县"):
        if dest.endswith(suffix) and len(dest) - len(suffix) >= 2:
            dest = dest[: -len(suffix)]
            break
    return dest.strip()


def _dedupe_queries(queries: List[str]) -> List[str]:
    result: List[str] = []
    seen = set()
    for query in queries:
        cleaned = re.sub(r"\s+", " ", (query or "").strip())
        if not cleaned:
            continue
        key = cleaned.lower()
        if key in seen:
            continue
        seen.add(key)
        result.append(cleaned)
    return result


def _build_cover_query_ladder(cover_query: str, destination: str) -> List[str]:
    sanitized = _sanitize_query(cover_query)
    core = _destination_core(destination)
    skyline = _sanitize_query(f"{core} skyline") if core else ""
    dest_query = _sanitize_query(destination)
    return _dedupe_queries([sanitized, skyline, dest_query])


def _build_activity_query_ladder(image_query: str, activity_name: str) -> List[str]:
    return _dedupe_queries([_sanitize_query(image_query), _sanitize_query(activity_name)])


def _is_bad_title(title: str) -> bool:
    lowered = (title or "").lower()
    return any(word in lowered for word in _BAD_WORDS)


def _looks_like_local_or_remote(path: str) -> bool:
    if not path:
        return False
    return path.startswith("http://") or path.startswith("https://") or path.startswith("/static/") or path.startswith("/assets/")


def _placeholder_cover(destination: str) -> str:
    """为非预置目的地生成带目的地名称的本地 SVG 占位封面，避免误用其他城市照片。"""
    dest = (destination or "旅行目的地").strip() or "旅行目的地"
    digest = hashlib.sha1(dest.encode("utf-8")).hexdigest()
    filename = f"cover_placeholder_{digest[:10]}.svg"
    target = config.IMG_CACHE_DIR / filename
    if not target.exists():
        palettes = [
            ("#1e293b", "#1d4ed8", "#38bdf8"),
            ("#0f172a", "#0f766e", "#5eead4"),
            ("#312e81", "#7c3aed", "#f0abfc"),
            ("#3b0764", "#be185d", "#fdba74"),
        ]
        c1, c2, c3 = palettes[int(digest[:2], 16) % len(palettes)]
        safe_dest = dest.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")[:20]
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="500" viewBox="0 0 1200 500">'
            "<defs>"
            '<linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
            f'<stop offset="0%" stop-color="{c1}"/>'
            f'<stop offset="55%" stop-color="{c2}"/>'
            f'<stop offset="100%" stop-color="{c3}"/>'
            "</linearGradient>"
            '<radialGradient id="r" cx="78%" cy="22%" r="60%">'
            '<stop offset="0%" stop-color="#ffffff" stop-opacity="0.35"/>'
            '<stop offset="100%" stop-color="#ffffff" stop-opacity="0"/>'
            "</radialGradient>"
            "</defs>"
            '<rect width="1200" height="500" fill="url(#g)"/>'
            '<rect width="1200" height="500" fill="url(#r)"/>'
            '<g opacity="0.18" fill="#ffffff">'
            '<circle cx="900" cy="110" r="70"/>'
            '<path d="M0 420 L190 260 L350 400 L520 300 L720 440 L900 330 L1200 460 L1200 500 L0 500 Z"/>'
            '<path d="M0 470 L230 370 L430 470 L650 390 L900 480 L1200 410 L1200 500 L0 500 Z"/>'
            "</g>"
            '<text x="64" y="300" font-family="\'Noto Sans SC\',\'Microsoft YaHei\',sans-serif" '
            f'font-size="72" font-weight="700" fill="#ffffff" opacity="0.96">{safe_dest}</text>'
            '<text x="66" y="356" font-family="Inter,Arial,sans-serif" font-size="26" letter-spacing="4" '
            'fill="#ffffff" opacity="0.72">AI TRAVEL AGENT · DESTINATION COVER</text>'
            "</svg>"
        )
        try:
            config.IMG_CACHE_DIR.mkdir(parents=True, exist_ok=True)
            target.write_text(svg, encoding="utf-8")
        except Exception:
            return ""
    return f"/static/img_cache/{filename}"


def _cache_lookup(key: str) -> Optional[str]:
    if _db is None:
        return None
    cached = _db.get_cached_image(key)
    if not cached:
        return None
    local = cached.get("local_path") or ""
    image_url = cached.get("image_url") or ""
    if local and (config.IMG_CACHE_DIR / local).exists():
        return f"/static/img_cache/{local}"
    return image_url or None


def is_cover_cached(destination: str, cover_query: str = "") -> bool:
    """判断目的地封面是否已命中预置图或本地/远端持久化缓存（无需再发起网络请求）。"""
    dest = (destination or "").strip()
    if not dest:
        return True
    if _match_destination_cover(dest):
        return True
    ladder = _build_cover_query_ladder(cover_query or dest, dest)
    if not ladder:
        return False
    key = f"cover:{_normalize_cache_query(ladder[0])}"
    return bool(_cache_lookup(key))


# ----------------------------------------------------------------- 候选图打分
def _candidate_dims(candidate: Dict[str, Any]) -> Tuple[int, int]:
    try:
        return int(candidate.get("width") or 0), int(candidate.get("height") or 0)
    except (TypeError, ValueError):
        return 0, 0


def _is_dirty_candidate(candidate: Dict[str, Any]) -> bool:
    url = str(candidate.get("url") or "").strip()
    if not url:
        return True
    filename = url.split("?", 1)[0].rsplit("/", 1)[-1]
    title = str(candidate.get("title") or "")
    if _is_bad_title(title) or _is_bad_title(filename):
        return True
    mime = str(candidate.get("mime") or "").lower()
    if mime and mime not in _ALLOWED_MIME:
        return True
    if not mime and not _IMAGE_EXT_RE.search(filename):
        return True
    width, height = _candidate_dims(candidate)
    if width and height and (width < _MIN_DIMENSION or height < _MIN_DIMENSION):
        return True
    return False


def _score_candidate(candidate: Dict[str, Any], is_cover: bool) -> Optional[float]:
    """返回候选图得分；返回 None 表示直接淘汰。"""
    if _is_dirty_candidate(candidate):
        return None
    width, height = _candidate_dims(candidate)
    if width <= 0 or height <= 0:
        return 10.0 if is_cover else 20.0
    ratio = width / height
    if is_cover:
        if ratio < 0.9:
            return None
        if ratio >= 1.25:
            if width >= 800:
                base = 100.0
            elif width >= 600:
                base = 80.0
            else:
                base = 45.0
        elif ratio >= 1.0:
            base = 70.0 if width >= 600 else 40.0
        else:
            # 0.9 <= ratio < 1.0：不淘汰但仅作低分候选
            base = 25.0
        return base + min(width, 2000) / 10000.0
    # 活动图：偏向横图与高清图
    score = 50.0
    if ratio >= 1.25 and width >= 600:
        score += 30.0
    elif ratio >= 1.0:
        score += 15.0
    if width >= 1200:
        score += 20.0
    elif width >= 800:
        score += 15.0
    elif width >= 600:
        score += 8.0
    if height >= 600:
        score += 5.0
    return score + min(width, 2400) / 10000.0


def _rank_candidates(candidates: List[Dict[str, Any]], is_cover: bool) -> List[Dict[str, Any]]:
    scored = []
    seen_urls = set()
    for index, candidate in enumerate(candidates):
        url = str(candidate.get("url") or "").strip()
        if not url or url in seen_urls:
            continue
        score = _score_candidate(candidate, is_cover)
        if score is None:
            continue
        seen_urls.add(url)
        scored.append((score, -index, candidate))
    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [item[2] for item in scored]


# ------------------------------------------------------------- 网络请求与熔断
class _RequestState:
    """单次配图流程共享的截止时间与熔断计数。"""

    def __init__(self, deadline: float):
        self.deadline = deadline
        self.consecutive_failures = 0
        self.tripped = False
        # 限制并发 API 请求数，降低 Wikimedia 429 限流概率
        self.api_semaphore = asyncio.Semaphore(_API_CONCURRENCY)
        # 生产配图开启快速路由：优先单一数据源，避免不必要的并发请求触发限流
        self.fast_mode = False

    def remaining(self) -> float:
        return self.deadline - asyncio.get_running_loop().time()

    def record_success(self) -> None:
        self.consecutive_failures = 0

    def record_failure(self) -> None:
        self.consecutive_failures += 1
        if self.consecutive_failures >= _BREAKER_THRESHOLD:
            self.tripped = True


async def _http_get_with_retry(
    client: httpx.AsyncClient,
    url: str,
    params: Optional[Dict[str, Any]] = None,
) -> Any:
    """对 Wikimedia 429 限流做轻量重试，其他状态原样返回。"""
    resp = None
    for attempt in range(_HTTP_MAX_RETRIES):
        if params is None:
            resp = await client.get(url)
        else:
            resp = await client.get(url, params=params)
        if resp.status_code != 429 or attempt >= _HTTP_MAX_RETRIES - 1:
            return resp
        retry_after = ""
        try:
            retry_after = str((getattr(resp, "headers", None) or {}).get("Retry-After") or "")
        except Exception:
            retry_after = ""
        try:
            delay = min(float(retry_after), 0.8) if retry_after else 0.5
        except (TypeError, ValueError):
            delay = 0.5
        await asyncio.sleep(delay)
    return resp


async def _fetch_wiki_candidates(
    client: httpx.AsyncClient,
    query: str,
    lang: str,
    state: _RequestState,
) -> List[Dict[str, Any]]:
    if state.tripped:
        return []
    async with state.api_semaphore:
        resp = await _http_get_with_retry(
            client,
            f"https://{lang}.wikipedia.org/w/api.php",
            params={
                "action": "query",
                "generator": "search",
                "gsrsearch": query,
                "gsrlimit": _WIKI_LIMIT,
                "prop": "pageimages",
                "piprop": "thumbnail",
                "pithumbsize": _THUMB_SIZE,
                "format": "json",
            },
        )
    if resp.status_code != 200:
        return []
    state.record_success()
    pages = (resp.json().get("query") or {}).get("pages") or {}
    ordered = sorted(pages.values(), key=lambda page: page.get("index", 99))
    candidates: List[Dict[str, Any]] = []
    for page in ordered:
        thumb = page.get("thumbnail") or {}
        url = thumb.get("source")
        if not url:
            continue
        candidates.append(
            {
                "title": page.get("title", ""),
                "url": url,
                "width": int(thumb.get("width") or 0),
                "height": int(thumb.get("height") or 0),
                "mime": "",
            }
        )
    return candidates


async def _fetch_commons_candidates(
    client: httpx.AsyncClient,
    query: str,
    state: _RequestState,
) -> List[Dict[str, Any]]:
    if state.tripped:
        return []
    async with state.api_semaphore:
        resp = await _http_get_with_retry(
            client,
            "https://commons.wikimedia.org/w/api.php",
            params={
                "action": "query",
                "generator": "search",
                "gsrsearch": f"{query} filetype:bitmap",
                "gsrnamespace": 6,
                "gsrlimit": _COMMONS_LIMIT,
                "prop": "imageinfo",
                "iiprop": "url|size|mime",
                "iiurlwidth": _THUMB_SIZE,
                "format": "json",
            },
        )
    if resp.status_code != 200:
        return []
    state.record_success()
    pages = (resp.json().get("query") or {}).get("pages") or {}
    ordered = sorted(pages.values(), key=lambda page: page.get("index", 99))
    candidates: List[Dict[str, Any]] = []
    for page in ordered:
        infos = page.get("imageinfo") or []
        if not infos:
            continue
        info = infos[0]
        # 优先保留 thumburl，避免下载多 MB 的原图
        url = info.get("thumburl") or info.get("url")
        if not url:
            continue
        candidates.append(
            {
                "title": page.get("title", ""),
                "url": url,
                "width": int(info.get("width") or 0),
                "height": int(info.get("height") or 0),
                "mime": str(info.get("mime") or ""),
            }
        )
    return candidates


async def _search_candidates(
    client: httpx.AsyncClient,
    query: str,
    state: _RequestState,
) -> List[Dict[str, Any]]:
    """按查询词语种路由：中文查 zh.wikipedia；纯英文并行查 en.wikipedia 与 Commons。"""
    if not query or state.tripped:
        return []
    if getattr(state, "fast_mode", False):
        # 优先单一数据源，命中即返回，显著减少 Wikimedia API 请求量并规避 429 限流
        if _has_chinese(query):
            primary = await _fetch_wiki_candidates(client, query, "zh", state)
            if _rank_candidates(primary, False):
                return primary
            return await _fetch_commons_candidates(client, query, state)
        primary = await _fetch_wiki_candidates(client, query, "en", state)
        if _rank_candidates(primary, False):
            return primary
        return await _fetch_commons_candidates(client, query, state)
    if _has_chinese(query):
        jobs = [_fetch_wiki_candidates(client, query, "zh", state)]
    else:
        jobs = [
            _fetch_wiki_candidates(client, query, "en", state),
            _fetch_commons_candidates(client, query, state),
        ]
    results = await asyncio.gather(*jobs, return_exceptions=True)
    candidates: List[Dict[str, Any]] = []
    for result in results:
        if isinstance(result, BaseException):
            if isinstance(
                result,
                (asyncio.TimeoutError, TimeoutError, httpx.TimeoutException, httpx.TransportError),
            ):
                state.record_failure()
            continue
        if isinstance(result, list):
            candidates.extend(result)
    return candidates


_WIKIMEDIA_THUMB_HOST = "thumb.wikimedia.org"
_WIKIMEDIA_UPLOAD_HOST = "upload.wikimedia.org"
_WIKIMEDIA_THUMB_WIDTH = 1280  # Wikimedia 缩略图标准宽度档位，避免非常规尺寸返回 400
_WIKIMEDIA_DIRECT_FILE_RE = re.compile(r"^/wikipedia/commons/([0-9a-fA-F])/([0-9a-fA-F]{2})/([^/]+)$")


def _build_thumbnail_url(url: str) -> str:
    """优先走 Wikimedia 缩略图 CDN（thumb.wikimedia.org），减小下载体积并规避原图域名限流。"""
    try:
        parts = urlsplit(url)
    except Exception:
        return url
    host = (parts.netloc or "").lower()
    if host not in (_WIKIMEDIA_UPLOAD_HOST, _WIKIMEDIA_THUMB_HOST):
        return url
    path = parts.path or ""
    scheme = parts.scheme or "https"
    if host == _WIKIMEDIA_THUMB_HOST:
        return url
    if "/thumb/" in path:
        return urlunsplit((scheme, _WIKIMEDIA_THUMB_HOST, path, parts.query, ""))
    match = _WIKIMEDIA_DIRECT_FILE_RE.match(path)
    if not match:
        return url
    filename = match.group(3)
    if not _IMAGE_EXT_RE.search(filename) or filename.lower().endswith((".svg", ".gif")):
        return url
    thumb_path = (
        f"/wikipedia/commons/thumb/{match.group(1)}/{match.group(2)}/{filename}/"
        f"{_WIKIMEDIA_THUMB_WIDTH}px-{filename}"
    )
    return urlunsplit((scheme, _WIKIMEDIA_THUMB_HOST, thumb_path, parts.query, ""))


async def _download_to_cache(client: httpx.AsyncClient, source_url: str) -> Optional[str]:
    name_hash = hashlib.sha1(source_url.encode("utf-8")).hexdigest()
    lowered = source_url.split("?", 1)[0].lower()
    if lowered.endswith(".png"):
        ext = ".png"
    elif lowered.endswith(".webp"):
        ext = ".webp"
    else:
        ext = ".jpg"
    filename = f"{name_hash}{ext}"
    target = config.IMG_CACHE_DIR / filename
    if target.exists() and target.stat().st_size > 0:
        return f"/static/img_cache/{filename}"
    fetch_url = _build_thumbnail_url(source_url)
    resp = await _http_get_with_retry(client, fetch_url)
    if resp.status_code != 200 or not resp.content:
        return None
    content_type = (resp.headers.get("content-type") or "").lower()
    if content_type and not (content_type.startswith("image/") or "octet-stream" in content_type):
        return None
    try:
        config.IMG_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        target.write_bytes(resp.content)
    except Exception:
        return None
    return f"/static/img_cache/{filename}"


async def _resolve_uncached(
    client: httpx.AsyncClient,
    ladder: List[str],
    is_cover: bool,
    state: _RequestState,
) -> Optional[Tuple[str, str]]:
    """按降级队列逐级召回并下载最佳候选，返回 (本地路径, 远端 URL)。"""
    for query in ladder:
        if state.tripped or state.remaining() <= 0:
            break
        try:
            candidates = await _search_candidates(client, query, state)
        except (asyncio.TimeoutError, TimeoutError, httpx.TimeoutException, httpx.TransportError):
            state.record_failure()
            continue
        except Exception:
            continue
        ranked = _rank_candidates(candidates, is_cover)
        if not ranked:
            continue
        for candidate in ranked[:2]:
            if state.tripped or state.remaining() <= 0:
                break
            try:
                local_path = await _download_to_cache(client, candidate["url"])
            except (asyncio.TimeoutError, TimeoutError, httpx.TimeoutException, httpx.TransportError):
                state.record_failure()
                local_path = None
            except Exception:
                local_path = None
            if local_path:
                return local_path, candidate["url"]
    return None


async def _resolve_image(
    ladder: List[str],
    is_cover: bool,
    client: httpx.AsyncClient,
    state: _RequestState,
    semaphore: asyncio.Semaphore,
) -> Optional[str]:
    if not ladder:
        return None
    normalized = _normalize_cache_query(ladder[0])
    if not normalized:
        return None
    key = f"{'cover' if is_cover else 'act'}:{normalized}"
    cached = _cache_lookup(key)
    if cached:
        return cached
    if state.tripped or state.remaining() <= 0:
        return None
    async with semaphore:
        if state.tripped or state.remaining() <= 0:
            return None
        timeout = min(_PER_IMAGE_TIMEOUT, state.remaining())
        if timeout <= 0:
            return None
        try:
            resolved = await asyncio.wait_for(
                _resolve_uncached(client, ladder, is_cover, state),
                timeout=timeout,
            )
        except (asyncio.TimeoutError, TimeoutError):
            state.record_failure()
            return None
        except Exception:
            return None
    if not resolved:
        return None
    local_path, source_url = resolved
    filename = local_path.rsplit("/", 1)[-1] if local_path.startswith("/static/img_cache/") else ""
    if _db is not None:
        # 仅在真正命中远端图片并成功落盘后写入持久化缓存
        _db.save_cached_image(key, source_url, filename)
    return local_path


async def enrich_itinerary_images(itinerary: ItineraryData) -> ItineraryData:
    """为封面与核心活动匹配实景图；任何异常均静默降级到本地兜底图，绝不中断主流程。"""
    destination = (itinerary.destination or "").strip()

    def _fallback_cover() -> str:
        return _match_destination_cover(destination) or _placeholder_cover(destination)

    def _fallback_activity(act: Any) -> str:
        return _CATEGORY_FALLBACK.get(act.category, "/assets/cat-culture.png")

    try:
        # 封面：优先使用预置城市封面（Tier 0），并纠正历史数据中的错配封面/占位图
        preset_cover = _match_destination_cover(destination)
        asset_city = _ASSET_DESTINATIONS.get(itinerary.cover_image)
        if asset_city and destination and asset_city != destination and not (
            destination in asset_city or asset_city in destination
        ):
            itinerary.cover_image = ""
        if "cover_placeholder_" in (itinerary.cover_image or ""):
            itinerary.cover_image = ""
        if preset_cover and not _looks_like_local_or_remote(itinerary.cover_image):
            itinerary.cover_image = preset_cover

        # 组装封面与活动图解析任务（封面与活动共享同一轮请求预算）
        targets = []  # (is_cover, 目标对象, 降级查询队列)
        if not _looks_like_local_or_remote(itinerary.cover_image):
            cover_ladder = _build_cover_query_ladder(itinerary.cover_image_query, destination)
            targets.append((True, itinerary, cover_ladder))

        for day in itinerary.days:
            for act in day.activities:
                if _looks_like_local_or_remote(act.image_url):
                    continue
                ladder = _build_activity_query_ladder(act.image_query, act.name)
                if ladder:
                    targets.append((False, act, ladder))
                else:
                    act.image_url = _fallback_activity(act)

        if targets:
            loop = asyncio.get_running_loop()
            deadline = loop.time() + _TOTAL_BUDGET_SECONDS
            state = _RequestState(deadline)
            state.fast_mode = True
            semaphore = asyncio.Semaphore(max(1, config.IMAGE_CONCURRENCY))
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(_HTTP_TIMEOUT),
                follow_redirects=True,
                trust_env=True,
                headers=_HEADERS,
            ) as client:
                tasks = [
                    asyncio.create_task(
                        _resolve_image(ladder, is_cover, client, state, semaphore)
                    )
                    for is_cover, _target, ladder in targets
                ]
                remaining = max(0.0, deadline - loop.time())
                done, pending = await asyncio.wait(tasks, timeout=remaining)
                for task in pending:
                    task.cancel()
                if pending:
                    await asyncio.gather(*pending, return_exceptions=True)
                results = []
                for task in tasks:
                    if task in done:
                        try:
                            results.append(task.result())
                        except Exception:
                            results.append(None)
                    else:
                        results.append(None)
            for (is_cover, target, _ladder), result in zip(targets, results):
                if is_cover:
                    itinerary.cover_image = result or _fallback_cover()
                else:
                    target.image_url = result or _fallback_activity(target)
    except Exception:
        # 最终兜底：保证不裂图，且不会误用其他城市封面
        if not itinerary.cover_image:
            itinerary.cover_image = _fallback_cover()
        for day in itinerary.days:
            for act in day.activities:
                if not act.image_url:
                    act.image_url = _fallback_activity(act)
    return itinerary
