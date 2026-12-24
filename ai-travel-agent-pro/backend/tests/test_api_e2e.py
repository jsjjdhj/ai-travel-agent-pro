"""
覆盖 DESIGN.md 核心测试用例（TC-01 ~ TC-06）的自动化验收测试套件。
采用 Monkeypatch 隔离外部 DeepSeek API 调用，无需消耗 Token 即可 3 秒跑完全链路校验。
运行：
    cd backend
    pytest -v tests/test_api_e2e.py
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import List, Tuple

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import agents.orchestrator as orch
import main as main_module
from database import Database
from schemas import (
    Accommodation,
    Activity,
    BudgetBreakdown,
    CritiqueReport,
    CritiqueScores,
    DayPlan,
    ItineraryData,
    ResearchSource,
    SuggestedMemory,
    TripRequest,
)


def _parse_sse_events(raw_text: str) -> List[Tuple[str, dict]]:
    events: List[Tuple[str, dict]] = []
    for block in raw_text.strip().split("\n\n"):
        ev_name = ""
        ev_data = ""
        for line in block.splitlines():
            if line.startswith("event:"):
                ev_name = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                ev_data = line.split(":", 1)[1].strip()
        if ev_name and ev_data:
            events.append((ev_name, json.loads(ev_data)))
    return events


@pytest.fixture()
def client(tmp_path, monkeypatch):
    test_db = Database(tmp_path / "e2e_test.db")
    monkeypatch.setattr(main_module, "db", test_db)
    monkeypatch.setattr(orch, "db", test_db)
    return TestClient(main_module.app)


def test_tc02_profile_memory_crud(client: TestClient):
    """TC-02（长期记忆读写）：验证 GET / PUT /api/profile 持久化。"""
    resp = client.get("/api/profile")
    assert resp.status_code == 200
    assert resp.json()["id"] == 1

    put_resp = client.put(
        "/api/profile",
        json={
            "dietary_prefs": "不吃辣、少油",
            "default_pace": "悠闲",
            "interests": ["博物馆", "古城慢逛"],
            "dislikes": ["不早起(9点后)", "爬山"],
        },
    )
    assert put_resp.status_code == 200
    data = put_resp.json()
    assert data["dietary_prefs"] == "不吃辣、少油"
    assert "爬山" in data["dislikes"]


def test_tc01_tc03_tc04_tc06_full_lifecycle(client: TestClient, monkeypatch):
    """覆盖 TC-01(反思闭环)、TC-03(多轮微调+版本回退)、TC-04(精准时段ICS)、TC-06(配图回填)。"""
    draft_overbudget = ItineraryData(
        trip_title="大理 2 日洱海慢生活",
        destination="大理",
        start_date="2026-12-20",
        num_days=2,
        budget_limit=2000,
        estimated_total_cost=2600,
        cover_image_query="Dali Erhai Lake",
        budget_breakdown=BudgetBreakdown(accommodation=1200, dining=800, tickets_and_activities=300, local_transport=300),
        days=[
            DayPlan(
                day=1, date="2026-12-20", theme="古城漫步", daily_cost=1300,
                activities=[Activity(time_slot="09:30 - 12:00", name="崇圣寺三塔", district="大理市", category="culture", estimated_cost=75)],
                accommodation=Accommodation(name="豪华海景房", area="双廊", estimated_cost=600),
            ),
            DayPlan(
                day=2, date="2026-12-21", theme="环海骑行", daily_cost=1300,
                activities=[Activity(time_slot="10:00 - 13:00", name="喜洲古镇", district="喜洲", category="sightseeing", estimated_cost=40)],
            ),
        ],
    )
    revised_ok = draft_overbudget.model_copy(
        update={
            "estimated_total_cost": 1820,
            "budget_breakdown": BudgetBreakdown(accommodation=800, dining=520, tickets_and_activities=260, local_transport=240),
        }
    )

    monkeypatch.setattr(orch, "create_deepseek_client", lambda api_key=None: object())
    monkeypatch.setattr(
        orch,
        "run_researcher",
        lambda c, r, p: ("大理冬季阳光充足，三塔门票75元。", [ResearchSource(title="大理文旅", url="https://example.com/dali")]),
    )
    monkeypatch.setattr(orch, "generate_draft_itinerary", lambda c, r, p, n: draft_overbudget)
    monkeypatch.setattr(orch, "revise_itinerary", lambda c, r, p, cur, cr: revised_ok)

    def _fake_eval(c, itin, r, p, round_num):
        if round_num == 1:
            return CritiqueReport(
                round=1,
                rule_check_passed=False,
                rule_violations=["预算超支"],
                scores=CritiqueScores(route_efficiency=8, pacing_balance=8, preference_match=7, practicality=8),
                overall_score=7.8,
                issues=["超出预算上限 2000 元"],
                revision_instructions="降低住宿档次",
                passed=False,
            )
        return CritiqueReport(
            round=2,
            rule_check_passed=True,
            rule_violations=[],
            scores=CritiqueScores(route_efficiency=9, pacing_balance=9, preference_match=9, practicality=9),
            overall_score=9.0,
            issues=[],
            revision_instructions="通过",
            passed=True,
        )

    monkeypatch.setattr(orch, "evaluate_itinerary", _fake_eval)

    async def _fake_enrich(itin):
        itin.cover_image = "/static/img_cache/mock_dali.jpg"
        for d in itin.days:
            for a in d.activities:
                if not a.image_url:
                    a.image_url = "/assets/cat-culture.png"
        return itin

    monkeypatch.setattr(orch, "enrich_itinerary_images", _fake_enrich)

    # 1. 触发生成 SSE 闭环
    gen_resp = client.post(
        "/api/trips/generate",
        json={
            "destination": "大理",
            "start_date": "2026-12-20",
            "num_days": 2,
            "budget_limit": 2000,
            "travelers": "情侣",
            "pace": "悠闲",
        },
        headers={"X-DeepSeek-API-Key": "sk-mock-key"},
    )
    assert gen_resp.status_code == 200
    events = _parse_sse_events(gen_resp.text)
    event_names = [e[0] for e in events]
    assert "sources" in event_names
    assert "draft" in event_names
    assert event_names.count("critique") == 2  # Round 1 未过 -> 自动修正 -> Round 2 通过
    assert "final" in event_names

    final_payload = dict(events)["final"]
    trip_id = final_payload["trip_id"]
    assert final_payload["trip"]["itinerary"]["cover_image"] == "/static/img_cache/mock_dali.jpg"
    assert final_payload["trip"]["itinerary"]["estimated_total_cost"] == 1820

    # 2. 触发局部微调 + 自动偏好提炼
    refined_itin = revised_ok.model_copy(update={"estimated_total_cost": 1680})
    monkeypatch.setattr(
        orch,
        "refine_itinerary",
        lambda c, cur, p, hist, msg: (refined_itin, "Day 2 换为室内白族扎染馆，预算降 140 元", "已为您把 Day 2 调整为室内体验！", True),
    )
    monkeypatch.setattr(
        orch,
        "extract_candidate_memories",
        lambda c, msg, p: [SuggestedMemory(field="interests", value="室内手作体验", reason="用户偏好室内活动")],
    )

    ref_resp = client.post(
        f"/api/trips/{trip_id}/refine",
        json={"message": "Day 2 下午换室内，我以后都更喜欢室内体验"},
        headers={"X-DeepSeek-API-Key": "sk-mock-key"},
    )
    ref_events = dict(_parse_sse_events(ref_resp.text))
    assert ref_events["final"]["version_num"] == 2
    assert len(ref_events["final"]["suggested_memories"]) == 1

    # 3. 验证版本一键回退至 v1
    rb_resp = client.post(f"/api/trips/{trip_id}/rollback/1")
    assert rb_resp.status_code == 200
    assert rb_resp.json()["current_version"] == 1
    assert rb_resp.json()["itinerary"]["estimated_total_cost"] == 1820

    # 4. 验证精准时段 .ics 与 .md 导出
    ics_resp = client.get(f"/api/trips/{trip_id}/export?format=ics")
    assert ics_resp.status_code == 200
    assert "BEGIN:VCALENDAR" in ics_resp.text
    assert "DTSTART:20261220T093000" in ics_resp.text
    assert "DTEND:20261220T120000" in ics_resp.text

    md_resp = client.get(f"/api/trips/{trip_id}/export?format=md")
    assert md_resp.status_code == 200
    assert "# 大理 2 日洱海慢生活" in md_resp.text


def test_refine_off_topic_keeps_version(client: TestClient, monkeypatch):
    """与行程无关的发言不生成新版本，assistant 消息不关联版本。"""
    itin = ItineraryData(
        trip_title="青岛 1 日老城漫步",
        destination="青岛",
        start_date="2026-12-20",
        num_days=1,
        budget_limit=2000,
        estimated_total_cost=1500,
        days=[
            DayPlan(
                day=1, date="2026-12-20", theme="老城漫步", daily_cost=1500,
                activities=[Activity(time_slot="09:30 - 12:00", name="栈桥", district="市南", estimated_cost=0)],
            )
        ],
    )
    orch.db.create_trip(trip_id="trip-offtopic", itinerary=itin, constraints={"destination": "青岛"})

    monkeypatch.setattr(orch, "create_deepseek_client", lambda api_key=None: object())
    monkeypatch.setattr(
        orch,
        "refine_itinerary",
        lambda c, cur, p, hist, msg: (cur.model_copy(deep=True), "", "我只负责当前行程的调整，无法处理该请求。", False),
    )
    monkeypatch.setattr(orch, "extract_candidate_memories", lambda c, msg, p: [])

    resp = client.post(
        "/api/trips/trip-offtopic/refine",
        json={"message": "帮我写个冒泡排序"},
        headers={"X-DeepSeek-API-Key": "sk-mock-key"},
    )
    final = dict(_parse_sse_events(resp.text))["final"]
    assert final["is_itinerary_change"] is False
    assert final["version_num"] == 1

    detail = client.get("/api/trips/trip-offtopic").json()
    assert len(detail["versions"]) == 1
    assert detail["chat_messages"][-1]["related_version"] is None


def test_tc05_missing_api_key_graceful_sse_error(client: TestClient, monkeypatch):
    """TC-05（异常容错）：未传 API Key 时通过 SSE error 事件友好返回，不崩溃。"""
    import agents.llm_client as llm_mod

    monkeypatch.setattr(llm_mod, "DEEPSEEK_API_KEY", "")
    resp = client.post(
        "/api/trips/generate",
        json={
            "destination": "西安",
            "start_date": "2026-12-20",
            "num_days": 3,
            "budget_limit": 3000,
        },
    )
    assert resp.status_code == 200
    events = dict(_parse_sse_events(resp.text))
    assert "error" in events
    assert "API Key" in events["error"]["message"]


def _fast_pass_fixture(client: TestClient, monkeypatch):
    """构造 Round 1 预算超支 -> Round 2 修正后硬校验通过的确定性场景。"""
    draft_overbudget = ItineraryData(
        trip_title="大理 2 日洱海慢生活",
        destination="大理",
        start_date="2026-12-20",
        num_days=2,
        budget_limit=2000,
        estimated_total_cost=2600,
        cover_image_query="Dali Erhai Lake",
        budget_breakdown=BudgetBreakdown(accommodation=1200, dining=800, tickets_and_activities=300, local_transport=300),
        days=[
            DayPlan(
                day=1, date="2026-12-20", theme="古城漫步", daily_cost=1300,
                activities=[Activity(time_slot="09:30 - 12:00", name="崇圣寺三塔", district="大理市", category="culture", estimated_cost=75)],
                accommodation=Accommodation(name="豪华海景房", area="双廊", estimated_cost=600),
            ),
            DayPlan(
                day=2, date="2026-12-21", theme="环海骑行", daily_cost=1300,
                activities=[Activity(time_slot="10:00 - 13:00", name="喜洲古镇", district="喜洲", category="sightseeing", estimated_cost=40)],
            ),
        ],
    )
    revised_ok = draft_overbudget.model_copy(
        update={
            "estimated_total_cost": 1820,
            "budget_breakdown": BudgetBreakdown(
                accommodation=800, dining=520, tickets_and_activities=260, local_transport=240
            ),
        }
    )
    monkeypatch.setattr(orch, "create_deepseek_client", lambda api_key=None: object())
    monkeypatch.setattr(
        orch,
        "run_researcher",
        lambda c, r, p: ("大理冬季阳光充足，三塔门票75元。", [ResearchSource(title="大理文旅", url="https://example.com/dali")]),
    )
    monkeypatch.setattr(orch, "generate_draft_itinerary", lambda c, r, p, n: draft_overbudget)
    monkeypatch.setattr(orch, "revise_itinerary", lambda c, r, p, cur, cr: revised_ok)

    async def _identity_coords(itin):
        return itin

    async def _identity_images(itin):
        return itin

    monkeypatch.setattr(orch, "enrich_itinerary_coords", _identity_coords)
    monkeypatch.setattr(orch, "enrich_itinerary_images", _identity_images)
    return draft_overbudget, revised_ok


def test_skip_round2_critic_llm_fast_converges_with_two_round_history(client: TestClient, monkeypatch):
    """开启 SKIP_ROUND2_CRITIC_LLM=True 且 Round 2 硬校验通过：Critic LLM 只调用 1 次，反思仍保留 2 轮。"""
    draft, revised = _fast_pass_fixture(client, monkeypatch)
    monkeypatch.setattr(orch.config, "SKIP_ROUND2_CRITIC_LLM", True)
    eval_calls: List[int] = []

    def _fake_eval(c, itin, r, p, round_num):
        eval_calls.append(round_num)
        if round_num == 1:
            return CritiqueReport(
                round=1,
                rule_check_passed=False,
                rule_violations=["预算超支"],
                scores=CritiqueScores(route_efficiency=8, pacing_balance=8, preference_match=7, practicality=8),
                overall_score=7.8,
                issues=["超出预算上限 2000 元"],
                revision_instructions="降低住宿档次",
                passed=False,
            )
        # 若被调用说明没有走快速收敛分支
        return CritiqueReport(round=2, rule_check_passed=True, passed=True, overall_score=9.2)

    monkeypatch.setattr(orch, "evaluate_itinerary", _fake_eval)

    resp = client.post(
        "/api/trips/generate",
        json={
            "destination": "大理",
            "start_date": "2026-12-20",
            "num_days": 2,
            "budget_limit": 2000,
            "travelers": "情侣",
            "pace": "悠闲",
        },
        headers={"X-DeepSeek-API-Key": "sk-mock-key"},
    )
    assert resp.status_code == 200
    events = _parse_sse_events(resp.text)
    event_names = [e[0] for e in events]
    assert event_names.count("draft") == 1
    assert event_names.count("revise") == 1
    assert event_names.count("critique") == 2
    assert "final" in event_names
    assert eval_calls == [1]

    critiques = [payload["report"] for name, payload in events if name == "critique"]
    assert [c["round"] for c in critiques] == [1, 2]
    fast_report = critiques[1]
    assert fast_report["rule_check_passed"] is True
    assert fast_report["rule_violations"] == []
    assert fast_report["issues"] == []
    assert fast_report["passed"] is True
    assert 1.0 <= fast_report["overall_score"] <= 10.0
    assert fast_report["overall_score"] > critiques[0]["overall_score"]
    for key in ("route_efficiency", "pacing_balance", "preference_match", "practicality"):
        assert 1.0 <= fast_report["scores"][key] <= 10.0
    assert "快速收敛" in fast_report["revision_instructions"]

    final_payload = dict(events)["final"]
    trip_id = final_payload["trip_id"]
    detail = client.get(f"/api/trips/{trip_id}").json()
    assert len(detail["critique_logs"]) == 2
    assert detail["critique_logs"][-1]["round"] == 2
    assert detail["critique_logs"][-1]["passed"] is True
    assert detail["itinerary"]["estimated_total_cost"] == revised.estimated_total_cost


def test_preheat_uses_deep_copy_and_does_not_pollute_main_itinerary(tmp_path, monkeypatch):
    """后台配图预热必须使用初稿深拷贝副本，绝不修改主流程行程对象。"""
    test_db = Database(tmp_path / "preheat_test.db")
    monkeypatch.setattr(orch, "db", test_db)
    monkeypatch.setattr(orch.config, "SKIP_ROUND2_CRITIC_LLM", True)

    draft = ItineraryData(
        trip_title="大理 2 日洱海慢生活",
        destination="大理",
        start_date="2026-12-20",
        num_days=2,
        budget_limit=2000,
        estimated_total_cost=2600,
        days=[
            DayPlan(
                day=1, date="2026-12-20", theme="古城漫步", daily_cost=1300,
                activities=[Activity(time_slot="09:30 - 12:00", name="崇圣寺三塔", district="大理市", category="culture")],
            ),
            DayPlan(
                day=2, date="2026-12-21", theme="环海骑行", daily_cost=1300,
                activities=[Activity(time_slot="10:00 - 13:00", name="喜洲古镇", district="喜洲", category="sightseeing")],
            ),
        ],
    )
    revised = draft.model_copy(update={"estimated_total_cost": 1820})

    monkeypatch.setattr(orch, "create_deepseek_client", lambda api_key=None: object())
    monkeypatch.setattr(orch, "run_researcher", lambda c, r, p: ("调研摘要", []))
    monkeypatch.setattr(orch, "generate_draft_itinerary", lambda c, r, p, n: draft)
    monkeypatch.setattr(orch, "revise_itinerary", lambda c, r, p, cur, cr: revised)

    async def _identity_coords(itin):
        return itin

    monkeypatch.setattr(orch, "enrich_itinerary_coords", _identity_coords)

    preheat_args = []

    async def _fake_images(itin):
        await asyncio.sleep(0.02)
        if itin is not draft and itin is not revised and itin.days:
            preheat_args.append(itin)
            itin.trip_title = "被预热污染"
            itin.estimated_total_cost = 99999
            for d in itin.days:
                for a in d.activities:
                    a.image_url = "/polluted.jpg"
        return itin

    monkeypatch.setattr(orch, "enrich_itinerary_images", _fake_images)

    def _fake_eval(c, itin, r, p, round_num):
        if round_num == 1:
            return CritiqueReport(
                round=1,
                rule_check_passed=False,
                rule_violations=["预算超支"],
                scores=CritiqueScores(),
                overall_score=7.8,
                issues=["预算超支"],
                revision_instructions="降低预算",
                passed=False,
            )
        return CritiqueReport(round=2, passed=True, rule_check_passed=True)

    monkeypatch.setattr(orch, "evaluate_itinerary", _fake_eval)

    req = TripRequest(destination="大理", start_date="2026-12-20", num_days=2, budget_limit=2000, pace="悠闲")

    async def _run():
        chunks = []
        async for chunk in orch.generate_trip_stream(req):
            chunks.append(chunk)
        return "".join(chunks)

    raw = asyncio.run(_run())
    events = _parse_sse_events(raw)
    final_payload = dict(events)["final"]
    final_itin = final_payload["trip"]["itinerary"]
    assert draft.trip_title == "大理 2 日洱海慢生活"
    assert draft.estimated_total_cost == 2600
    assert preheat_args and all(arg is not draft for arg in preheat_args)
    assert final_itin["trip_title"] == "大理 2 日洱海慢生活"
    assert final_itin["estimated_total_cost"] == 1820
    assert all(not a.get("image_url") for d in final_itin["days"] for a in d["activities"])


def test_preheat_tasks_are_cancelled_on_stream_error(tmp_path, monkeypatch):
    """流程提前报错时，未完成的预热任务必须被取消且不泄漏。"""
    test_db = Database(tmp_path / "preheat_leak_test.db")
    monkeypatch.setattr(orch, "db", test_db)
    monkeypatch.setattr(orch.config, "SKIP_ROUND2_CRITIC_LLM", True)

    draft = ItineraryData(
        trip_title="大理 1 日",
        destination="大理",
        start_date="2026-12-20",
        num_days=1,
        budget_limit=2000,
        estimated_total_cost=1500,
        days=[
            DayPlan(
                day=1, date="2026-12-20", theme="漫步", daily_cost=1500,
                activities=[Activity(time_slot="09:30 - 12:00", name="崇圣寺三塔", district="大理市")],
            )
        ],
    )
    monkeypatch.setattr(orch, "create_deepseek_client", lambda api_key=None: object())
    monkeypatch.setattr(orch, "run_researcher", lambda c, r, p: ("调研摘要", []))
    monkeypatch.setattr(orch, "generate_draft_itinerary", lambda c, r, p, n: draft)

    async def _identity_coords(itin):
        return itin

    async def _hang_images(itin):
        await asyncio.sleep(30)

    def _boom_eval(c, itin, r, p, round_num):
        raise RuntimeError("critic boom")

    monkeypatch.setattr(orch, "enrich_itinerary_coords", _identity_coords)
    monkeypatch.setattr(orch, "enrich_itinerary_images", _hang_images)
    monkeypatch.setattr(orch, "evaluate_itinerary", _boom_eval)

    req = TripRequest(destination="大理", start_date="2026-12-20", num_days=1, budget_limit=2000)

    async def _run():
        chunks = []
        async for chunk in orch.generate_trip_stream(req):
            chunks.append(chunk)
        await asyncio.sleep(0)
        pending = [t for t in asyncio.all_tasks() if not t.done() and t is not asyncio.current_task()]
        return "".join(chunks), pending

    raw, pending = asyncio.run(_run())
    events = dict(_parse_sse_events(raw))
    assert "error" in events
    assert pending == []
