# 零密钥地理编码服务（SQLite 缓存 + Photon/Nominatim 双级降级 + Haversine 距离）
from __future__ import annotations

import asyncio
import math
import re
import time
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
# 城市中心被错误解析时，用来判断「被拒候选是否其实聚在同一座城市」
_MAX_CENTER_CLUSTER_KM = 30.0

# Nominatim 使用政策：全应用最多 1 请求/秒。这里给所有并发任务排一个全局时间槽，
# 避免 4 个并发活动请求把它打到限流（实测突发请求会收到 HTTP 429/629，导致后续
# 一大批活动拿不到坐标）。
_NOMINATIM_MIN_INTERVAL = 1.1
_NOMINATIM_NEXT_SLOT = 0.0


def _monotonic() -> float:
    return time.monotonic()


async def _wait_nominatim_slot() -> None:
    """按 Nominatim 使用政策串行化请求：每个调用分到一个不早于 1.1s 间隔的出发时间。"""
    global _NOMINATIM_NEXT_SLOT
    now = _monotonic()
    slot = max(now, _NOMINATIM_NEXT_SLOT)
    _NOMINATIM_NEXT_SLOT = slot + _NOMINATIM_MIN_INTERVAL
    delay = slot - now
    if delay > 0:
        await asyncio.sleep(delay)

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
    """单次行程解析共享的 provider 状态。

    Photon 与 Nominatim 是两个互相独立的服务：一个不可达时另一个仍可正常解析，
    必须分别熔断，否则 Photon 的连接错误会把整条 Nominatim 降级链路一起跳过。
    """

    def __init__(self) -> None:
        self.photon_down = False
        self.nominatim_down = False

    @property
    def network_down(self) -> bool:
        return self.photon_down and self.nominatim_down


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
        # 只熔断 Photon 自身，Nominatim 仍可作为兜底继续尝试
        state.photon_down = True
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
    await _wait_nominatim_slot()
    try:
        resp = await client.get(
            _NOMINATIM_URL,
            params={"q": query, "format": "json", "limit": 1},
        )
    except (asyncio.TimeoutError, TimeoutError, httpx.TimeoutException, httpx.TransportError):
        state.nominatim_down = True
        return None
    except Exception:
        return None
    if resp.status_code in (429, 629):
        # 被限流时立即停手，避免本次行程剩余请求继续撞限流
        state.nominatim_down = True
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
    """三级解析：SQLite geo_cache -> Photon -> Nominatim（provider 各自熔断）。"""
    cleaned = re.sub(r"\s+", " ", (query or "").strip())
    if not cleaned:
        return None
    cached = _cache_lookup(cache_key)
    if cached is not None:
        return cached
    if not state.photon_down:
        result = await _query_photon(client, cleaned, state)
        if result is not None:
            _cache_store(cache_key, result[0], result[1], result[2])
            return result
    if not state.nominatim_down:
        result = await _query_nominatim(client, cleaned, state)
        if result is not None:
            _cache_store(cache_key, result[0], result[1], result[2])
            return result
    return None


async def _resolve_city_center(
    destination: str,
    client: httpx.AsyncClient,
    state: _GeoState,
) -> Optional[Tuple[float, float, str]]:
    """解析目的地中心城市坐标。

    城市中心是 80km 防飞线校验的基准，必须比单个景点坐标更可靠。Photon 对中文
    城市名会命中同名小地名（「东京」曾被解析到浙江的同名村落，距东京 2000+ km），
    导致所有真实景点坐标都被防飞线逻辑丢弃。因此城市中心优先用行政边界数据更
    可靠的 Nominatim，仅在它没结果时才退回 Photon。

    缓存键升级为 city2:*：旧版 city:* 里可能躺着 Photon 写错的同名地点，直接
    弃用这些旧键，也让仍带错误城市中心的数据库可以自愈。
    """
    cleaned = re.sub(r"\s+", " ", (destination or "").strip())
    if not cleaned:
        return None
    key = f"city2:{cleaned.lower()}"
    cached = _cache_lookup(key)
    if cached is not None:
        return cached
    result: Optional[Tuple[float, float, str]] = None
    if not state.nominatim_down:
        result = await _query_nominatim(client, cleaned, state)
    if result is None and not state.photon_down:
        result = await _query_photon(client, cleaned, state)
    if result is not None:
        _cache_store(key, result[0], result[1], result[2])
        return result
    return None


def _largest_coordinate_cluster(
    candidates: List[Tuple[float, float, str]],
) -> List[Tuple[float, float, str]]:
    """返回彼此相距不超过 _MAX_CENTER_CLUSTER_KM 的最大候选簇。"""
    best: List[Tuple[float, float, str]] = []
    for seed in candidates:
        group = [
            cand
            for cand in candidates
            if haversine_km(seed[0], seed[1], cand[0], cand[1]) <= _MAX_CENTER_CLUSTER_KM
        ]
        if len(group) > len(best):
            best = group
    return best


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
) -> Tuple[
    Optional[Tuple[float, float, str]],
    Optional[Tuple[float, float, str]],
]:
    """解析单个活动的坐标。

    返回 ``(通过防飞线校验的候选, 因远离城市中心被拒的候选)``；后者留给上层在
    城市中心本身被错误解析时做聚簇兜底，不在这里直接丢弃。
    """
    if state.network_down:
        return None, None
    async with semaphore:
        if state.network_down:
            return None, None
        clean_name = _clean_activity_name(getattr(activity, "name", "") or "")
        query = " ".join(part for part in (destination.strip(), clean_name) if part).strip()
        candidate: Optional[Tuple[float, float, str]] = None
        rejected: Optional[Tuple[float, float, str]] = None
        if query:
            key = f"act:{query.lower()}"
            found = await _resolve_query(query, key, client, state)
            if found is not None:
                if _coordinate_allowed(found, city_center, activity):
                    candidate = found
                else:
                    rejected = found
        # 精确活动名无结果或被防飞线丢弃时，退化到「目的地 + 片区」
        district = str(getattr(activity, "district", "") or "").strip()
        if candidate is None and district:
            fallback_query = " ".join(part for part in (destination.strip(), district) if part).strip()
            if fallback_query:
                fallback_key = f"act:{fallback_query.lower()}"
                fallback = await _resolve_query(fallback_query, fallback_key, client, state)
                if fallback is not None:
                    if _coordinate_allowed(fallback, city_center, activity):
                        candidate = fallback
                    elif rejected is None:
                        rejected = fallback
        return candidate, rejected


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
                    city_center = await _resolve_city_center(destination, client, state)
                if not state.network_down:
                    semaphore = asyncio.Semaphore(_MAX_CONCURRENCY)
                    outcomes = await asyncio.gather(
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
                    accepted: List[Tuple[Any, Tuple[float, float, str]]] = []
                    rejected: List[Tuple[Any, Tuple[float, float, str]]] = []
                    for activity, (chosen, far_candidate) in zip(pending, outcomes):
                        if chosen is not None:
                            accepted.append((activity, chosen))
                        elif far_candidate is not None:
                            rejected.append((activity, far_candidate))
                    # 若一个都没通过，但被拒候选彼此聚在同一片区域（通常就是真正的
                    # 目的地城市），说明城市中心解析错了：改用该簇质心为基准重新接纳。
                    if not accepted and len(rejected) >= 2:
                        cluster = _largest_coordinate_cluster([c for _, c in rejected])
                        if len(cluster) >= 2:
                            cluster_ids = {id(c) for c in cluster}
                            accepted = [(a, c) for a, c in rejected if id(c) in cluster_ids]
                    for activity, chosen in accepted:
                        activity.lat = round(chosen[0], 6)
                        activity.lng = round(chosen[1], 6)
        _apply_day_distances(itinerary)
    except Exception:
        # 静默降级：任何网络/解析异常都不阻塞主流程
        try:
            _apply_day_distances(itinerary)
        except Exception:
            pass
    return itinerary
