# 零密钥地理编码服务（SQLite 缓存 + Photon/Nominatim 双级降级 + Haversine 距离）
from __future__ import annotations

import asyncio
import math
import re
from typing import Any, Dict, List, Optional, Tuple

import httpx

from schemas import ItineraryData

try:
    from database import db as _db
except Exception:  # pragma: no cover
    _db = None

_PHOTON_URL = "https://photon.komoot.io/api/"
_NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
_USER_AGENT = "AITravelAgentPro/1.2"

# 单次请求超时与防跨省飞线阈值
_REQUEST_TIMEOUT = 4.0
_MAX_CITY_DISTANCE_KM = 80.0
_MAX_CONCURRENCY = 4

_PAREN_RE = re.compile(r"\([^)]*\)|（[^）]*）|\[[^\]]*\]|【[^】]*】|\{[^}]*\}")
_MEAL_PREFIX_RE = re.compile(
    r"^\s*(?:早餐|午餐|晚餐|午膳|晚膳|早午餐|下午茶|夜宵)\s*[：:·\-—]?\s*"
)
_REMOTE_DISTRICT_RE = re.compile(r"(?:市|县|旗|镇|乡|自治县|自治州)$")


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """计算两个 WGS-84 坐标点之间的球面直线距离（公里）。"""
    try:
        lat1, lng1, lat2, lng2 = float(lat1), float(lng1), float(lat2), float(lng2)
    except (TypeError, ValueError):
        return 0.0
    radius = 6371.0088
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lng2 - lng1)
    a = (
        math.sin(d_phi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    )
    return 2 * radius * math.asin(min(1.0, math.sqrt(a)))


def _valid_coords(lat: Any, lng: Any) -> Optional[Tuple[float, float]]:
    if lat is None or lng is None:
        return None
    try:
        lat_f = float(lat)
        lng_f = float(lng)
    except (TypeError, ValueError):
        return None
    if not (-90.0 <= lat_f <= 90.0 and -180.0 <= lng_f <= 180.0):
        return None
    if lat_f == 0.0 and lng_f == 0.0:
        return None
    return lat_f, lng_f


def _has_valid_coords(activity: Any) -> bool:
    return _valid_coords(getattr(activity, "lat", None), getattr(activity, "lng", None)) is not None


def _clean_activity_name(name: str) -> str:
    """去除中英文括号及内部修饰，并去掉餐次前缀。"""
    text = _PAREN_RE.sub(" ", name or "")
    text = _MEAL_PREFIX_RE.sub("", text)
    text = re.sub(r"\s+", " ", text).strip(" ,，;；:：/|·-–—")
    return text


def _is_explicit_remote_district(activity: Any) -> bool:
    """判断是否为明确的远郊区县（如都江堰市、广汉市、宇治市）。"""
    district = str(getattr(activity, "district", "") or "").strip()
    if not district:
        return False
    return bool(_REMOTE_DISTRICT_RE.search(district))


class _GeoState:
    """单次行程解析共享的网络状态，网络不可用时快速降级避免重复等待。"""

    def __init__(self) -> None:
        self.network_down = False


def _cache_lookup(query_key: str) -> Optional[Tuple[float, float, str]]:
    if _db is None:
        return None
    try:
        row = _db.get_geo_cache(query_key)
    except Exception:
        return None
    if not row:
        return None
    if isinstance(row, dict):
        lat, lng, source = row.get("lat"), row.get("lng"), row.get("source") or "cache"
    elif isinstance(row, (tuple, list)) and len(row) >= 2:
        lat, lng = row[0], row[1]
        source = row[2] if len(row) > 2 else "cache"
    else:
        return None
    coords = _valid_coords(lat, lng)
    if coords is None:
        return None
    return coords[0], coords[1], str(source or "cache")


def _cache_store(query_key: str, lat: float, lng: float, source: str) -> None:
    if _db is None:
        return
    try:
        _db.set_geo_cache(query_key, float(lat), float(lng), source)
    except Exception:
        pass


async def _query_photon(
    client: httpx.AsyncClient,
    query: str,
    state: _GeoState,
) -> Optional[Tuple[float, float, str]]:
    try:
        resp = await client.get(_PHOTON_URL, params={"q": query, "limit": 1})
    except (asyncio.TimeoutError, TimeoutError, httpx.TimeoutException, httpx.TransportError):
        state.network_down = True
        return None
    except Exception:
        return None
    if resp.status_code != 200:
        return None
    try:
        payload = resp.json() or {}
        features = payload.get("features") or []
        if not features:
            return None
        coordinates = (features[0].get("geometry") or {}).get("coordinates") or []
        if len(coordinates) < 2:
            return None
        # GeoJSON 坐标顺序为 [lng, lat]
        coords = _valid_coords(coordinates[1], coordinates[0])
        if coords is None:
            return None
        return coords[0], coords[1], "photon"
    except Exception:
        return None


async def _query_nominatim(
    client: httpx.AsyncClient,
    query: str,
    state: _GeoState,
) -> Optional[Tuple[float, float, str]]:
    try:
        resp = await client.get(
            _NOMINATIM_URL,
            params={"q": query, "format": "json", "limit": 1},
        )
    except (asyncio.TimeoutError, TimeoutError, httpx.TimeoutException, httpx.TransportError):
        state.network_down = True
        return None
    except Exception:
        return None
    if resp.status_code != 200:
        return None
    try:
        items = resp.json() or []
        if not isinstance(items, list) or not items:
            return None
        first = items[0] or {}
        coords = _valid_coords(first.get("lat"), first.get("lon"))
        if coords is None:
            return None
        return coords[0], coords[1], "nominatim"
    except Exception:
        return None


async def _resolve_query(
    query: str,
    cache_key: str,
    client: httpx.AsyncClient,
    state: _GeoState,
) -> Optional[Tuple[float, float, str]]:
    """三级解析：SQLite geo_cache -> Photon -> Nominatim。"""
    cleaned = re.sub(r"\s+", " ", (query or "").strip())
    if not cleaned:
        return None
    cached = _cache_lookup(cache_key)
    if cached is not None:
        return cached
    if state.network_down:
        return None
    result = await _query_photon(client, cleaned, state)
    if result is not None:
        _cache_store(cache_key, result[0], result[1], result[2])
        return result
    if state.network_down:
        return None
    result = await _query_nominatim(client, cleaned, state)
    if result is not None:
        _cache_store(cache_key, result[0], result[1], result[2])
        return result
    return None


def _coordinate_allowed(
    candidate: Tuple[float, float, str],
    city_center: Optional[Tuple[float, float, str]],
    activity: Any,
) -> bool:
    """防跨省/跨市飞线：候选点距城市中心超过 80 km 且非明确远郊区县时丢弃。"""
    if city_center is None:
        return True
    distance = haversine_km(city_center[0], city_center[1], candidate[0], candidate[1])
    if distance <= _MAX_CITY_DISTANCE_KM:
        return True
    return _is_explicit_remote_district(activity)


async def _resolve_activity(
    activity: Any,
    destination: str,
    city_center: Optional[Tuple[float, float, str]],
    client: httpx.AsyncClient,
    state: _GeoState,
    semaphore: asyncio.Semaphore,
) -> None:
    if state.network_down:
        return
    async with semaphore:
        if state.network_down:
            return
        clean_name = _clean_activity_name(getattr(activity, "name", "") or "")
        query = " ".join(part for part in (destination.strip(), clean_name) if part).strip()
        candidate: Optional[Tuple[float, float, str]] = None
        if query:
            key = f"act:{query.lower()}"
            found = await _resolve_query(query, key, client, state)
            if found is not None and _coordinate_allowed(found, city_center, activity):
                candidate = found
        # 精确活动名无结果或被防飞线丢弃时，退化到「目的地 + 片区」
        district = str(getattr(activity, "district", "") or "").strip()
        if candidate is None and district:
            fallback_query = " ".join(part for part in (destination.strip(), district) if part).strip()
            if fallback_query:
                fallback_key = f"act:{fallback_query.lower()}"
                fallback = await _resolve_query(fallback_query, fallback_key, client, state)
                if fallback is not None and _coordinate_allowed(fallback, city_center, activity):
                    candidate = fallback
        if candidate is not None:
            lat, lng, _source = candidate
            activity.lat = round(lat, 6)
            activity.lng = round(lng, 6)


def _apply_day_distances(itinerary: ItineraryData) -> None:
    """累加每日相邻有效坐标点的直线距离，写入 day.total_distance_km（保留 1 位小数）。"""
    for day in itinerary.days:
        total = 0.0
        previous: Optional[Tuple[float, float]] = None
        for activity in day.activities:
            coords = _valid_coords(getattr(activity, "lat", None), getattr(activity, "lng", None))
            if coords is None:
                continue
            if previous is not None:
                total += haversine_km(previous[0], previous[1], coords[0], coords[1])
            previous = coords
        day.total_distance_km = round(total, 1)


async def enrich_itinerary_coords(itinerary: ItineraryData) -> ItineraryData:
    """为缺失坐标的活动解析 WGS-84 坐标，并计算每日直线跨度；任何异常均静默降级。"""
    try:
        destination = (itinerary.destination or "").strip()
        pending: List[Any] = [
            activity
            for day in itinerary.days
            for activity in day.activities
            if not _has_valid_coords(activity)
        ]
        if pending:
            state = _GeoState()
            headers = {"User-Agent": _USER_AGENT}
            async with httpx.AsyncClient(
                timeout=_REQUEST_TIMEOUT,
                follow_redirects=True,
                trust_env=True,
                headers=headers,
            ) as client:
                city_center: Optional[Tuple[float, float, str]] = None
                if destination:
                    city_center = await _resolve_query(
                        destination,
                        f"city:{destination.lower()}",
                        client,
                        state,
                    )
                if not state.network_down:
                    semaphore = asyncio.Semaphore(_MAX_CONCURRENCY)
                    await asyncio.gather(
                        *(
                            _resolve_activity(
                                activity,
                                destination,
                                city_center,
                                client,
                                state,
                                semaphore,
                            )
                            for activity in pending
                        )
                    )
        _apply_day_distances(itinerary)
    except Exception:
        # 静默降级：任何网络/解析异常都不阻塞主流程
        try:
            _apply_day_distances(itinerary)
        except Exception:
            pass
    return itinerary
