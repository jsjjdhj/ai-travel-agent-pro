"""
GeoResolver 回归测试：东京地图预览缺失的根因（城市中心误解析 + Photon 故障连带跳过 Nominatim）。
全部用内存假数据，不访问网络、不写数据库。
运行：
    cd backend
    pytest -v tests/test_geo_resolver.py
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import services.geo_resolver as geo  # noqa: E402
from schemas import Activity, DayPlan, ItineraryData  # noqa: E402


TOKYO_CENTER = (35.6768601, 139.7638947, "nominatim")
# 2026-12-21 实测被 Photon 写进 geo_cache 的错误「东京」：浙江的同名村落
BAD_TOKYO_CENTER = (29.1942668, 118.9800309, "photon")


class _MemCache:
    """替代 SQLite geo_cache 的内存缓存。"""

    def __init__(self, initial=None):
        self.store = dict(initial or {})

    def lookup(self, key):
        return self.store.get(key)

    def store_value(self, key, lat, lng, source):
        self.store[key] = (lat, lng, source)


def _install_cache(monkeypatch, cache: _MemCache):
    monkeypatch.setattr(geo, "_cache_lookup", cache.lookup)
    monkeypatch.setattr(geo, "_cache_store", cache.store_value)


def test_photon_transport_failure_still_falls_back_to_nominatim(monkeypatch):
    """Photon 连接失败只能熔断自己，不能把可用的 Nominatim 也跳过。"""
    _install_cache(monkeypatch, _MemCache())
    state = geo._GeoState()

    async def photon(client, query, st):
        st.photon_down = True  # 模拟 httpx.TransportError 分支
        return None

    async def nominatim(client, query, st):
        assert st.photon_down is True
        return TOKYO_CENTER

    monkeypatch.setattr(geo, "_query_photon", photon)
    monkeypatch.setattr(geo, "_query_nominatim", nominatim)

    result = asyncio.run(geo._resolve_query("东京 明治神宫", "act:东京 明治神宫", None, state))

    assert result == TOKYO_CENTER
    assert state.photon_down is True
    assert state.nominatim_down is False
    assert state.network_down is False


def test_city_center_prefers_nominatim_and_ignores_legacy_photon_cache(monkeypatch):
    """城市中心必须用 Nominatim；旧的 city:东京 错误缓存不能再被采信。"""
    cache = _MemCache({"city:东京": BAD_TOKYO_CENTER})
    _install_cache(monkeypatch, cache)
    calls = []

    async def photon(client, query, st):
        calls.append("photon")
        return BAD_TOKYO_CENTER

    async def nominatim(client, query, st):
        calls.append("nominatim")
        assert query == "东京"
        return TOKYO_CENTER

    monkeypatch.setattr(geo, "_query_photon", photon)
    monkeypatch.setattr(geo, "_query_nominatim", nominatim)

    center = asyncio.run(geo._resolve_city_center("东京", None, geo._GeoState()))

    assert center == TOKYO_CENTER
    assert calls == ["nominatim"]
    assert cache.store["city2:东京"] == TOKYO_CENTER

    # 第二次走新缓存，不再发任何请求
    calls.clear()
    again = asyncio.run(geo._resolve_city_center("东京", None, geo._GeoState()))
    assert again == TOKYO_CENTER
    assert calls == []


def test_enrich_tokyo_with_poisoned_legacy_center_and_photon_down(monkeypatch):
    """复现 2026-12-21 东京行程：旧缓存城市中心是浙江村落 + Photon 当前不可达。"""
    cache = _MemCache({"city:东京": BAD_TOKYO_CENTER})
    _install_cache(monkeypatch, cache)

    tokyo_coords = {
        "浅草": (35.7175966, 139.7975626, "nominatim"),
        "上野": (35.7116941, 139.7761709, "nominatim"),
        "押上": (35.7106071, 139.8127661, "nominatim"),
        "原宿": (35.6687049, 139.7053357, "nominatim"),
        "表参道": (35.6694748, 139.7026504, "nominatim"),
        "涩谷": (35.6589990, 139.7024447, "nominatim"),
    }

    async def photon(client, query, st):
        st.photon_down = True  # 当前网络实测：SSL UNEXPECTED_EOF -> ConnectError
        return None

    async def nominatim(client, query, st):
        if query == "东京":
            return TOKYO_CENTER
        for district, coords in tokyo_coords.items():
            if query == f"东京 {district}":
                return coords
        return None

    monkeypatch.setattr(geo, "_query_photon", photon)
    monkeypatch.setattr(geo, "_query_nominatim", nominatim)

    itinerary = ItineraryData(
        destination="东京",
        days=[
            DayPlan(
                day=1,
                activities=[
                    Activity(name="浅草寺与仲见世通", district="浅草"),
                    Activity(name="上野公园散步", district="上野"),
                    Activity(name="上野下町居酒屋晚餐", district="上野"),
                    Activity(name="晴空塔灯饰夜景", district="押上"),
                ],
            ),
            DayPlan(
                day=2,
                activities=[
                    Activity(name="明治神宫与代代木公园", district="原宿"),
                    Activity(name="原宿表参道 Citywalk", district="表参道"),
                    Activity(name="SHIBUYA SKY 日落夜景", district="涩谷"),
                    Activity(name="涩谷居酒屋晚餐", district="涩谷"),
                ],
            ),
        ],
    )

    result = asyncio.run(geo.enrich_itinerary_coords(itinerary))

    activities = [a for day in result.days for a in day.activities]
    assert all(a.lat is not None and a.lng is not None for a in activities)
    assert 35.6 < activities[0].lat < 35.8 and 139.6 < activities[0].lng < 139.9
    assert cache.store["city2:东京"] == TOKYO_CENTER
    assert result.days[0].total_distance_km is not None and result.days[0].total_distance_km > 0
    assert result.days[1].total_distance_km is not None and result.days[1].total_distance_km > 0


def test_cluster_fallback_heals_wrong_city_center_even_if_providers_disagree(monkeypatch):
    """即使两个 provider 都把城市中心解析错，只要多数活动候选聚成一簇仍可接纳。"""
    _install_cache(monkeypatch, _MemCache())

    activity_coords = {
        "东京 浅草": (35.7175966, 139.7975626, "nominatim"),
        "东京 上野": (35.7116941, 139.7761709, "nominatim"),
        "东京 押上": (35.7106071, 139.8127661, "nominatim"),
    }

    async def photon(client, query, st):
        return None

    async def nominatim(client, query, st):
        if query == "东京":
            return BAD_TOKYO_CENTER  # 故意让城市中心解析错误
        return activity_coords.get(query)

    monkeypatch.setattr(geo, "_query_photon", photon)
    monkeypatch.setattr(geo, "_query_nominatim", nominatim)

    itinerary = ItineraryData(
        destination="东京",
        days=[
            DayPlan(
                day=1,
                activities=[
                    Activity(name="浅草寺", district="浅草"),
                    Activity(name="上野公园", district="上野"),
                    Activity(name="晴空塔", district="押上"),
                ],
            )
        ],
    )

    result = asyncio.run(geo.enrich_itinerary_coords(itinerary))
    acts = result.days[0].activities

    assert [round(a.lat, 5) for a in acts] == [35.7176, 35.71169, 35.71061]
    assert result.days[0].total_distance_km is not None and result.days[0].total_distance_km > 0


def test_nominatim_requests_are_spaced_at_least_one_per_second(monkeypatch):
    """Nominatim 政策要求最多 1 请求/秒：连续请求的出发时间必须按 1.1s 间隔排队。"""
    clock = [100.0]
    wakes = []
    monkeypatch.setattr(geo, "_NOMINATIM_NEXT_SLOT", 0.0)
    monkeypatch.setattr(geo, "_monotonic", lambda: clock[0])

    async def fake_sleep(seconds):
        clock[0] += seconds

    monkeypatch.setattr(geo.asyncio, "sleep", fake_sleep)

    async def run_three():
        for _ in range(3):
            await geo._wait_nominatim_slot()
            wakes.append(round(clock[0], 2))

    asyncio.run(run_three())

    assert wakes == [100.0, 101.1, 102.2]


def test_anti_flyline_still_rejects_far_same_name_candidate(monkeypatch):
    """城市中心可信时，防飞线仍会丢弃远端同名点并退化到「目的地 + 片区」。"""
    cache = _MemCache()
    _install_cache(monkeypatch, cache)
    calls = []

    async def photon(client, query, st):
        calls.append(query)
        if query == "成都":
            return (30.5728, 104.0665, "photon")
        if "武侯祠" in query:
            return (116.4074, 39.9042, "photon")  # 北京的同名点，应被拒
        if query == "成都 武侯区":
            return (30.6450, 104.0430, "photon")
        return None

    async def nominatim(client, query, st):
        return None

    monkeypatch.setattr(geo, "_query_photon", photon)
    monkeypatch.setattr(geo, "_query_nominatim", nominatim)

    itinerary = ItineraryData(
        destination="成都",
        days=[
            DayPlan(
                day=1,
                activities=[Activity(name="午餐：武侯祠（老字号午膳）", district="武侯区")],
            )
        ],
    )

    result = asyncio.run(geo.enrich_itinerary_coords(itinerary))
    act = result.days[0].activities[0]

    assert act.lat == 30.645 and act.lng == 104.043
    assert "成都 武侯区" in calls
