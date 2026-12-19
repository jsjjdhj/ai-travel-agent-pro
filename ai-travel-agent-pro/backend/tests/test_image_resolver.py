"""配图服务回归测试：查询词清洗、降级队列、候选图打分、路由与真实横图召回。"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Dict, Tuple

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
import services.image_resolver as resolver
from schemas import Activity, DayPlan, ItineraryData


def _image_size(path: Path) -> Tuple[int, int]:
    data = path.read_bytes()
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    if data[:2] == b"\xff\xd8":
        index = 2
        while index < len(data) - 9:
            if data[index] != 0xFF:
                index += 1
                continue
            marker = data[index + 1]
            if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
                index += 2
                continue
            length = int.from_bytes(data[index + 2 : index + 4], "big")
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                height = int.from_bytes(data[index + 5 : index + 7], "big")
                width = int.from_bytes(data[index + 7 : index + 9], "big")
                return width, height
            index += 2 + length
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        chunk = data[12:16]
        if chunk == b"VP8X":
            width = int.from_bytes(data[24:27], "little") + 1
            height = int.from_bytes(data[27:30], "little") + 1
            return width, height
        if chunk == b"VP8 ":
            width = int.from_bytes(data[26:28], "little") & 0x3FFF
            height = int.from_bytes(data[28:30], "little") & 0x3FFF
            return width, height
    raise AssertionError("不支持的图片格式")


def test_sanitize_query_strips_modifiers_and_truncates():
    raw = "Tokyo Marunouchi winter illumination with Tokyo Station night view"
    cleaned = resolver._sanitize_query(raw)
    assert cleaned == "Tokyo Marunouchi Station"
    assert len(cleaned.split()) <= 3
    for word in ("winter", "illumination", "with", "night", "view"):
        assert word not in cleaned.lower()


def test_sanitize_query_removes_brackets_and_subtitles():
    assert resolver._sanitize_query("武侯祠（成都馆区）") == "武侯祠"
    assert resolver._sanitize_query("Tokyo Station - Marunouchi Night View") == "Tokyo Station"
    assert resolver._sanitize_query("Copenhagen | Nyhavn winter") == "Copenhagen"
    assert resolver._sanitize_query("Dali·Erhai Lake photo") == "Dali"
    # 词内连字符保留
    assert resolver._sanitize_query("Nanzen-ji Temple") == "Nanzen-ji Temple"


def test_query_ladders_dedupe_and_degrade():
    cover = resolver._build_cover_query_ladder(
        "Tokyo Marunouchi winter illumination with Tokyo Station night view",
        "Tokyo",
    )
    assert cover == ["Tokyo Marunouchi Station", "Tokyo skyline", "Tokyo"]

    cover_empty = resolver._build_cover_query_ladder("", "西安市")
    assert cover_empty == ["西安 skyline", "西安市"]

    activity = resolver._build_activity_query_ladder("Sichuan cuisine（招牌）", "川菜馆")
    assert activity == ["Sichuan cuisine", "川菜馆"]


def test_candidate_scoring_and_ranking():
    dirty_map = {
        "title": "File:Tokyo station map.jpg",
        "url": "https://upload.wikimedia.org/wikipedia/commons/thumb/a/ab/Tokyo_station_map.jpg/1200px-Tokyo_station_map.jpg",
        "width": 1200,
        "height": 800,
        "mime": "image/jpeg",
    }
    portrait = {
        "title": "File:Tokyo tower portrait.jpg",
        "url": "https://upload.wikimedia.org/wikipedia/commons/thumb/a/ab/Tokyo_tower_portrait.jpg/600px-Tokyo_tower_portrait.jpg",
        "width": 600,
        "height": 1000,
        "mime": "image/jpeg",
    }
    secondary = {
        "title": "File:Tokyo station square.jpg",
        "url": "https://upload.wikimedia.org/wikipedia/commons/thumb/a/ab/Tokyo_station_square.jpg/800px-Tokyo_station_square.jpg",
        "width": 700,
        "height": 600,
        "mime": "image/jpeg",
    }
    high = {
        "title": "File:Tokyo station marunouchi.jpg",
        "url": "https://upload.wikimedia.org/wikipedia/commons/thumb/a/ab/Tokyo_station_marunouchi.jpg/1200px-Tokyo_station_marunouchi.jpg",
        "width": 1200,
        "height": 800,
        "mime": "image/jpeg",
    }
    assert resolver._score_candidate(dirty_map, True) is None
    assert resolver._score_candidate(portrait, True) is None
    secondary_score = resolver._score_candidate(secondary, True)
    high_score = resolver._score_candidate(high, True)
    assert secondary_score is not None and high_score is not None
    assert high_score > secondary_score

    ranked = resolver._rank_candidates([dirty_map, portrait, secondary, high], True)
    assert [item["url"] for item in ranked] == [high["url"], secondary["url"]]

    # 活动图允许竖图，但横图高清得分更高
    activity_portrait = resolver._score_candidate(portrait, False)
    activity_high = resolver._score_candidate(high, False)
    assert activity_portrait is not None and activity_high is not None
    assert activity_high > activity_portrait


class _FakeResponse:
    def __init__(self, payload, status_code=200, headers=None):
        self._payload = payload
        self.status_code = status_code
        self.headers = headers or {}

    def json(self):
        return self._payload


class _FakeClient:
    def __init__(self, payloads: Dict[str, dict]):
        self.payloads = payloads
        self.calls = []

    async def get(self, url, params=None):
        self.calls.append((url, params or {}))
        host = url.split("/")[2]
        return _FakeResponse(self.payloads.get(host, {}))


def test_search_candidates_routes_by_language():
    zh_payload = {
        "query": {
            "pages": {
                "1": {
                    "index": 1,
                    "title": "西安",
                    "thumbnail": {
                        "source": "https://upload.wikimedia.org/wikipedia/commons/thumb/a/ab/Xian.jpg/1200px-Xian.jpg",
                        "width": 1200,
                        "height": 800,
                    },
                }
            }
        }
    }
    en_payload = {
        "query": {
            "pages": {
                "1": {
                    "index": 1,
                    "title": "Tokyo Station",
                    "thumbnail": {
                        "source": "https://upload.wikimedia.org/wikipedia/commons/thumb/a/ab/Tokyo_Station.jpg/1200px-Tokyo_Station.jpg",
                        "width": 1200,
                        "height": 800,
                    },
                }
            }
        }
    }
    commons_payload = {
        "query": {
            "pages": {
                "1": {
                    "index": 1,
                    "title": "File:Tokyo Station facade.jpg",
                    "imageinfo": [
                        {
                            "mime": "image/jpeg",
                            "thumburl": "https://upload.wikimedia.org/wikipedia/commons/thumb/a/ab/Tokyo_Station_facade.jpg/1200px-Tokyo_Station_facade.jpg",
                            "url": "https://upload.wikimedia.org/wikipedia/commons/a/ab/Tokyo_Station_facade.jpg",
                            "width": 4000,
                            "height": 2667,
                        }
                    ],
                }
            }
        }
    }

    async def _run():
        zh_client = _FakeClient({"zh.wikipedia.org": zh_payload})
        state = resolver._RequestState(asyncio.get_running_loop().time() + 8.0)
        candidates = await resolver._search_candidates(zh_client, "西安", state)
        assert [call[0] for call in zh_client.calls] == ["https://zh.wikipedia.org/w/api.php"]
        assert zh_client.calls[0][1]["gsrlimit"] == 5
        assert zh_client.calls[0][1]["pithumbsize"] == 1200
        assert len(candidates) == 1
        state.record_success()

        en_client = _FakeClient(
            {
                "en.wikipedia.org": en_payload,
                "commons.wikimedia.org": commons_payload,
            }
        )
        candidates = await resolver._search_candidates(en_client, "Tokyo Station", state)
        hosts = sorted(call[0].split("/")[2] for call in en_client.calls)
        assert hosts == ["commons.wikimedia.org", "en.wikipedia.org"]
        assert "zh.wikipedia.org" not in hosts
        commons_call = next(call for call in en_client.calls if "commons.wikimedia.org" in call[0])
        assert commons_call[1]["gsrlimit"] == 12
        assert commons_call[1]["iiurlwidth"] == 1200
        assert commons_call[1]["iiprop"] == "url|size|mime"
        assert any("1200px-Tokyo_Station_facade.jpg" in c["url"] for c in candidates)

    asyncio.run(_run())


class _FakeDB:
    def __init__(self):
        self.saved = []
        self.map = {}

    def get_cached_image(self, key):
        return self.map.get(key)

    def save_cached_image(self, key, image_url, local_path):
        self.saved.append((key, image_url, local_path))
        self.map[key] = {"image_url": image_url, "local_path": local_path}


def test_fallback_result_not_persisted(monkeypatch, tmp_path):
    cache_dir = tmp_path / "img_cache"
    cache_dir.mkdir()
    monkeypatch.setattr(config, "IMG_CACHE_DIR", cache_dir)
    fake_db = _FakeDB()
    monkeypatch.setattr(resolver, "_db", fake_db)

    async def _no_candidates(client, query, state):
        return []

    monkeypatch.setattr(resolver, "_search_candidates", _no_candidates)
    itinerary = ItineraryData(destination="雷克雅未克", cover_image_query="Reykjavik winter night view")
    result = asyncio.run(resolver.enrich_itinerary_images(itinerary))
    assert "cover_placeholder_" in result.cover_image
    assert fake_db.saved == []


def test_successful_result_cached_with_normalized_key(monkeypatch, tmp_path):
    cache_dir = tmp_path / "img_cache"
    cache_dir.mkdir()
    monkeypatch.setattr(config, "IMG_CACHE_DIR", cache_dir)
    fake_db = _FakeDB()
    monkeypatch.setattr(resolver, "_db", fake_db)
    sample_file = cache_dir / "resolved.jpg"
    sample_file.write_bytes(b"\xff\xd8\xff\xd9")

    async def _candidates(client, query, state):
        return [
            {
                "title": "File:Tokyo Station.jpg",
                "url": "https://upload.wikimedia.org/wikipedia/commons/thumb/a/ab/Tokyo_Station.jpg/1200px-Tokyo_Station.jpg",
                "width": 1200,
                "height": 800,
                "mime": "image/jpeg",
            }
        ]

    async def _download(client, source_url):
        return "/static/img_cache/resolved.jpg"

    monkeypatch.setattr(resolver, "_search_candidates", _candidates)
    monkeypatch.setattr(resolver, "_download_to_cache", _download)
    itinerary = ItineraryData(
        destination="Osaka",
        cover_image_query="Tokyo Marunouchi winter illumination with Tokyo Station night view",
    )
    result = asyncio.run(resolver.enrich_itinerary_images(itinerary))
    assert result.cover_image == "/static/img_cache/resolved.jpg"
    assert fake_db.saved
    assert fake_db.saved[0][0] == "cover:tokyo marunouchi station"


@pytest.mark.parametrize("destination", ["雷克雅未克", "西安"])
def test_real_landscape_cover_recall(monkeypatch, tmp_path, destination):
    cache_dir = tmp_path / "img_cache"
    cache_dir.mkdir()
    monkeypatch.setattr(config, "IMG_CACHE_DIR", cache_dir)
    monkeypatch.setattr(resolver, "_db", None)

    itinerary = ItineraryData(destination=destination, cover_image_query="")
    result = asyncio.run(resolver.enrich_itinerary_images(itinerary))
    cover = result.cover_image
    assert cover.startswith("/static/img_cache/")
    assert "cover_placeholder_" not in cover
    filename = cover.rsplit("/", 1)[-1]
    local_file = cache_dir / filename
    assert local_file.exists() and local_file.stat().st_size > 0
    width, height = _image_size(local_file)
    assert width >= 600
    assert width >= height
