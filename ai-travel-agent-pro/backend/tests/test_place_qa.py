"""地点细节咨询（/place-qa）测试：只回答细节，绝不改动行程。

运行：
    cd backend
    pytest -v tests/test_place_qa.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import agents.orchestrator as orch
import main as main_module
from agents.place_qa import build_place_qa_messages
from database import Database
from schemas import (
    Accommodation,
    Activity,
    BudgetBreakdown,
    DayPlan,
    ItineraryData,
)


def _sample_itinerary(cost: int = 1340) -> ItineraryData:
    return ItineraryData(
        trip_title="台州临海府城 2 日悠闲漫游",
        destination="浙江台州",
        start_date="2026-12-20",
        num_days=2,
        budget_limit=3000,
        estimated_total_cost=cost,
        budget_breakdown=BudgetBreakdown(
            accommodation=160, dining=850, tickets_and_activities=200, local_transport=130
        ),
        days=[
            DayPlan(
                day=1,
                date="2026-12-20",
                theme="入住古城 · 龙兴寺午餐 · 城墙夜逛紫阳街",
                daily_cost=610,
                activities=[
                    Activity(
                        time_slot="10:00 - 12:00",
                        name="龙兴寺与白塔桥午餐",
                        district="巾山片区",
                        category="culture",
                        estimated_cost=140,
                        transport_tip="临海站打车约20分钟，先寄存行李",
                        description="千年古刹红墙唐塔，出寺步行紫阳街吃麦虾。",
                        backup_plan="人多先逛巾山塔群",
                    ),
                    Activity(
                        time_slot="14:00 - 16:30",
                        name="台州府城墙（揽胜门—兴善门）",
                        district="府城北固山",
                        category="sightseeing",
                        estimated_cost=120,
                        transport_tip="府城1号线免费公交约10分钟",
                        description="揽胜门登城缓行至兴善门，俯瞰宋韵府城。",
                        backup_plan="雨天改东湖廊亭与紫阳街",
                    ),
                ],
                accommodation=Accommodation(name="古城民宿", area="古城", estimated_cost=80),
            ),
            DayPlan(
                day=2,
                date="2026-12-21",
                theme="巾山巷弄 · 灵湖围炉",
                daily_cost=730,
                activities=[
                    Activity(
                        time_slot="14:00 - 16:30",
                        name="灵湖 Citywalk 与围炉茶馆",
                        district="灵湖片区",
                        category="leisure",
                        estimated_cost=80,
                        transport_tip="打车约15分钟",
                        description="环湖慢走看落叶水面。",
                        backup_plan="下雨改古城茶馆",
                    )
                ],
            ),
        ],
    )


@pytest.fixture()
def client(tmp_path, monkeypatch):
    test_db = Database(tmp_path / "place_qa_test.db")
    monkeypatch.setattr(main_module, "db", test_db)
    monkeypatch.setattr(orch, "db", test_db)
    test_db.create_trip(
        trip_id="trip-taizhou",
        itinerary=_sample_itinerary(),
        constraints={"destination": "浙江台州", "pace": "悠闲"},
    )
    return TestClient(main_module.app)


@pytest.fixture()
def fake_llm(monkeypatch):
    calls = []

    def _fake_generate(client, **kwargs):
        calls.append(kwargs)
        return {
            "answer": "龙兴寺附近停车位较少，建议把车停在巾山广场周边停车场后步行入寺。\n- 开放时间以寺院当日公告为准。",
            "sources": [
                {"title": "临海文旅官方公告", "url": "https://example.com/linhai-parking"},
                {"title": "重复来源", "url": "https://example.com/linhai-parking"},
            ],
        }

    monkeypatch.setattr(orch, "create_deepseek_client", lambda api_key=None: object())
    monkeypatch.setattr(orch, "generate_place_answer", _fake_generate)
    return calls


def _ask(client, payload, **kwargs):
    return client.post("/api/trips/trip-taizhou/place-qa", json=payload, **kwargs)


def _snapshot(client):
    detail = client.get("/api/trips/trip-taizhou").json()
    return {
        "current_version": detail["current_version"],
        "versions": detail["versions"],
        "itinerary": detail["itinerary"],
        "chat_messages": detail["chat_messages"],
        "research_sources": detail["research_sources"],
    }


def test_place_qa_answers_detail_without_touching_itinerary(client, fake_llm):
    before = _snapshot(client)

    resp = _ask(client, {"day": 1, "activity_index": 0, "question": "龙兴寺附近停车方便吗？"})
    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert "停车" in data["answer"]
    assert data["itinerary_changed"] is False
    assert data["current_version"] == 1
    assert data["version_num"] == 1
    assert data["day"] == 1
    assert data["activity_index"] == 0
    assert data["activity_name"] == "龙兴寺与白塔桥午餐"
    assert data["message"]["activity_name"] == "龙兴寺与白塔桥午餐"
    assert data["message"]["version_num"] == 1
    assert len(data["sources"]) == 1  # 重复 URL 已去重
    assert data["sources"][0]["url"] == "https://example.com/linhai-parking"

    # 关键断言：行程、版本栈、微调对话、调研来源完全没变
    after = _snapshot(client)
    assert after == before

    # 问答记录只进入独立表，不污染微调对话历史
    detail = client.get("/api/trips/trip-taizhou").json()
    assert len(detail["chat_messages"]) == 0
    assert len(detail["place_qa_messages"]) == 1
    assert detail["place_qa_messages"][0]["question"] == "龙兴寺附近停车方便吗？"
    assert detail["place_qa_messages"][0]["sources"][0]["title"] == "临海文旅官方公告"

    # 传给 LLM 的上下文只针对被问的这一站
    assert len(fake_llm) == 1
    kw = fake_llm[0]
    assert kw["activity"].name == "龙兴寺与白塔桥午餐"
    assert kw["activity_order"] == 0
    assert kw["day"].day == 1
    assert kw["history"] == []
    assert kw["question"] == "龙兴寺附近停车方便吗？"


def test_change_request_via_place_qa_still_creates_no_version(client, fake_llm, monkeypatch):
    """即使问题听起来像“调整行程”，地点咨询入口也绝不改行程/不新增版本。"""
    before = _snapshot(client)
    monkeypatch.setattr(
        orch,
        "generate_place_answer",
        lambda client, **kw: {
            "answer": "地点咨询只会回答这一站的细节，不会修改行程。如需调整时间或预算，请使用右侧「AI 行程微调助手」。",
            "sources": [],
        },
    )
    resp = _ask(client, {"day": 1, "activity_index": 1, "question": "把这站改到下午，再压缩 200 元预算"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["itinerary_changed"] is False
    assert "不会修改行程" in data["answer"]
    assert _snapshot(client) == before
    detail = client.get("/api/trips/trip-taizhou").json()
    assert detail["current_version"] == 1
    assert len(detail["versions"]) == 1
    assert len(detail["chat_messages"]) == 0
    assert len(detail["place_qa_messages"]) == 1


def test_place_qa_thread_is_scoped_by_activity_and_version(client, fake_llm):
    _ask(client, {"day": 1, "activity_index": 0, "question": "龙兴寺几点关门？"})
    _ask(client, {"day": 1, "activity_index": 0, "question": "停车位多吗？"})
    _ask(client, {"day": 1, "activity_index": 1, "question": "府城墙上能推婴儿车吗？"})

    # 同一地点第二次提问带上该地点的历史；不同地点互不串话
    assert len(fake_llm[1]["history"]) == 1
    assert fake_llm[1]["history"][0].question == "龙兴寺几点关门？"
    assert fake_llm[2]["history"] == []

    # 历史版本：给数据库追加 v2（行程不同），按 version_num=1 提问仍定位旧版活动
    trip = orch.db.get_trip("trip-taizhou")
    changed = _sample_itinerary(cost=1200)
    changed.days[0].activities[0].name = "龙兴寺（新版本改名）"
    orch.db.add_version("trip-taizhou", changed, trip.critique_logs, "测试版本")
    assert orch.db.get_trip("trip-taizhou").current_version == 2

    resp_v1 = _ask(
        client,
        {"day": 1, "activity_index": 0, "question": "旧版这里停车呢？", "version_num": 1},
    )
    assert resp_v1.status_code == 200
    data_v1 = resp_v1.json()
    assert data_v1["version_num"] == 1
    assert data_v1["activity_name"] == "龙兴寺与白塔桥午餐"
    assert data_v1["current_version"] == 2  # 只读，不会改变当前版本
    assert len(fake_llm[3]["history"]) == 2  # 仍属于 v1 同地点的线程

    # 当前版本 v2 的同序号活动是另一个名字 → 历史线程不串用
    resp_v2 = _ask(client, {"day": 1, "activity_index": 0, "question": "现在这里几点开门？"})
    assert resp_v2.status_code == 200
    assert resp_v2.json()["activity_name"] == "龙兴寺（新版本改名）"
    assert fake_llm[4]["history"] == []
    assert orch.db.get_trip("trip-taizhou").current_version == 2


def test_place_qa_validation_errors_leave_trip_untouched(client, fake_llm):
    before = _snapshot(client)

    assert _ask(client, {"day": 1, "activity_index": 0, "question": ""}).status_code == 422
    assert _ask(client, {"day": 1, "activity_index": 0, "question": "   "}).status_code == 422
    assert _ask(client, {"day": 1, "activity_index": 0, "question": "x" * 501}).status_code == 422
    assert _ask(client, {"day": 9, "activity_index": 0, "question": "开放时间？"}).status_code == 404
    assert _ask(client, {"day": 2, "activity_index": 5, "question": "开放时间？"}).status_code == 404
    resp = client.post(
        "/api/trips/not-exist/place-qa",
        json={"day": 1, "activity_index": 0, "question": "开放时间？"},
    )
    assert resp.status_code == 404

    assert fake_llm == []  # 参数非法时不会调用模型
    assert _snapshot(client) == before
    assert client.get("/api/trips/trip-taizhou").json()["place_qa_messages"] == []


def test_place_qa_llm_failure_returns_error_and_saves_nothing(client, monkeypatch):
    monkeypatch.setattr(orch, "create_deepseek_client", lambda api_key=None: object())

    def _boom(client, **kwargs):
        raise RuntimeError("upstream timeout")

    monkeypatch.setattr(orch, "generate_place_answer", _boom)
    before = _snapshot(client)
    resp = _ask(client, {"day": 1, "activity_index": 0, "question": "附近有停车场吗？"})
    assert resp.status_code == 502
    assert "地点咨询暂时不可用" in resp.json()["detail"]
    assert _snapshot(client) == before
    assert client.get("/api/trips/trip-taizhou").json()["place_qa_messages"] == []


def test_place_qa_missing_api_key_is_service_error(client, monkeypatch):
    monkeypatch.setattr(
        orch,
        "create_deepseek_client",
        lambda api_key=None: (_ for _ in ()).throw(ValueError("未配置 DeepSeek API Key")),
    )
    resp = _ask(client, {"day": 1, "activity_index": 0, "question": "开放时间？"})
    assert resp.status_code == 503
    assert "API Key" in resp.json()["detail"]


def test_place_qa_prompt_keeps_scope_and_context():
    itin = _sample_itinerary()
    day = itin.days[0]
    messages = build_place_qa_messages(
        trip_title=itin.trip_title,
        destination=itin.destination,
        total_days=len(itin.days),
        day=day,
        activity=day.activities[0],
        activity_order=0,
        history=[],
        question="附近停车方便吗？",
    )
    system, user = messages[0]["content"], messages[1]["content"]
    assert "不要重新规划行程" in system
    assert "地点咨询不会修改行程" in system
    assert "deepseek_web_search" in system
    assert "禁止编造" in system
    assert "龙兴寺与白塔桥午餐" in user
    assert "巾山片区" in user
    assert "附近停车方便吗？" in user
    assert "台州府城墙" not in user  # 不把其他景点塞给模型，聚焦这一站


def test_delete_trip_cleans_place_qa_messages(client, fake_llm):
    assert _ask(client, {"day": 1, "activity_index": 0, "question": "停车方便吗？"}).status_code == 200
    assert client.delete("/api/trips/trip-taizhou").status_code == 200
    assert client.get("/api/trips/trip-taizhou").status_code == 404
    rows = orch.db._connect().execute(
        "SELECT COUNT(*) AS c FROM place_qa_messages WHERE trip_id=?", ("trip-taizhou",)
    ).fetchone()
    assert rows["c"] == 0
