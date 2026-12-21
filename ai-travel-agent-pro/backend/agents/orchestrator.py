# 状态流编排与 SSE 事件生成器
from __future__ import annotations

import asyncio
import json
from typing import Any, AsyncIterator, Dict, Optional
from uuid import uuid4

from agents.critic import evaluate_itinerary
from agents.llm_client import create_deepseek_client
from agents.memory_extractor import extract_candidate_memories
from agents.planner import generate_draft_itinerary, refine_itinerary, revise_itinerary
from agents.place_qa import generate_place_answer
from agents.researcher import run_researcher
from database import db
from schemas import (
    CritiqueReport,
    ItineraryData,
    PlaceQuestionRequest,
    PlaceQuestionResponse,
    ResearchSource,
    SuggestedMemory,
    TripRequest,
)
from services.geo_resolver import enrich_itinerary_coords
from services.image_resolver import enrich_itinerary_images


def _sse(event: str, data: Dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _memory_summary(profile: Any) -> str:
    bits = []
    if getattr(profile, "dietary_prefs", ""):
        bits.append(profile.dietary_prefs)
    if getattr(profile, "default_pace", ""):
        bits.append(f"{profile.default_pace}节奏")
    for item in getattr(profile, "interests", []) or []:
        bits.append(item)
    for item in getattr(profile, "dislikes", []) or []:
        bits.append(f"避开:{item}")
    return "、".join(bits) or "无特殊长期偏好"


async def generate_trip_stream(req: TripRequest, api_key: Optional[str] = None) -> AsyncIterator[str]:
    """POST /api/trips/generate 的 SSE 事件流：step → sources → draft → critique → final / error。"""
    try:
        yield _sse(
            "step",
            {"step": "memory", "status": "running", "message": "[Memory] 正在从 SQLite 读取长期偏好画像..."},
        )
        profile = db.get_profile()
        yield _sse(
            "step",
            {
                "step": "memory",
                "status": "done",
                "message": f"[Memory] 已注入长期记忆：{_memory_summary(profile)}",
            },
        )

        try:
            client = create_deepseek_client(api_key)
        except Exception as exc:
            yield _sse("error", {"message": str(exc)})
            return

        research_summary = ""
        sources: list[ResearchSource] = []
        yield _sse(
            "step",
            {
                "step": "researching",
                "status": "running",
                "message": f"[Researcher] 调用 deepseek_web_search 执行四维定向调研：{req.destination}（{req.num_days}天）...",
            },
        )
        try:
            research_summary, sources = await asyncio.to_thread(run_researcher, client, req, profile)
        except Exception as exc:
            yield _sse("error", {"message": f"联网调研失败：{exc}"})
            return
        yield _sse("sources", {"sources": [s.model_dump() for s in (sources or [])]})
        yield _sse(
            "step",
            {
                "step": "researching",
                "status": "done",
                "message": f"[Researcher] 检索完成，提取 {len(sources or [])} 条权威来源（开放时间/餐饮/住宿/气候）。",
            },
        )

        yield _sse(
            "step",
            {
                "step": "planning",
                "status": "running",
                "message": "[Planner] 正在按 JSON Schema 生成结构化行程初稿 (v1)...",
            },
        )
        try:
            draft: ItineraryData = await asyncio.to_thread(
                generate_draft_itinerary, client, req, profile, research_summary
            )
        except Exception as exc:
            yield _sse("error", {"message": f"行程初稿生成失败：{exc}"})
            return
        yield _sse("draft", {"itinerary": draft.model_dump()})
        yield _sse(
            "step",
            {"step": "planning", "status": "done", "message": "[Planner] v1 初稿生成完毕，Pydantic 强类型校验通过。"},
        )

        # Planner 初稿生成后、Critic 评审前：解析景点坐标并计算每日直线跨度
        yield _sse(
            "step",
            {
                "step": "geocoding",
                "status": "running",
                "message": "正在解析景点坐标并校验路线跨度...",
            },
        )
        try:
            draft = await enrich_itinerary_coords(draft)
        except Exception:
            pass
        yield _sse(
            "step",
            {
                "step": "geocoding",
                "status": "done",
                "message": "[GeoResolver] 已完成景点坐标解析与每日路线跨度计算。",
            },
        )

        final: ItineraryData = draft
        critiques: list[CritiqueReport] = []
        round_num = 1
        try:
            while True:
                yield _sse(
                    "step",
                    {
                        "step": "critiquing",
                        "status": "running",
                        "message": f"[Critic Round {round_num}] 执行 Python 规则硬校验 + 四维语义打分...",
                    },
                )
                report = await asyncio.to_thread(evaluate_itinerary, client, final, req, profile, round_num)
                critiques.append(report)
                yield _sse("critique", {"report": report.model_dump()})

                if report.passed:
                    yield _sse(
                        "step",
                        {
                            "step": "critiquing",
                            "status": "done",
                            "message": (
                                f"[Critic Round {round_num}] 评审通过！规则校验达标，"
                                f"综合评分 {report.overall_score:.1f}/10"
                            ),
                        },
                    )
                    if round_num == 1:
                        yield _sse(
                            "step",
                            {
                                "step": "revising",
                                "status": "done",
                                "message": "[Planner] Round 1 一次通过，无需定向修正。",
                            },
                        )
                    break

                yield _sse(
                    "step",
                    {
                        "step": "critiquing",
                        "status": "warn",
                        "message": (
                            f"[Critic Round {round_num}] 发现问题：均分 {report.overall_score:.1f}/10，"
                            f"{'触发定向修正' if round_num < 2 else '已达最大修正轮次'}。"
                        ),
                    },
                )

                if round_num >= 2:
                    yield _sse(
                        "step",
                        {
                            "step": "revising",
                            "status": "done",
                            "message": "[Planner] 已完成最大轮次修正，采用当前最优方案落盘。",
                        },
                    )
                    break

                yield _sse(
                    "step",
                    {
                        "step": "revising",
                        "status": "running",
                        "message": (
                            f"[Planner Round {round_num + 1}] 收到 Critic 修改指令："
                            f"{report.revision_instructions[:80]}"
                        ),
                    },
                )
                final = await asyncio.to_thread(revise_itinerary, client, req, profile, final, report)
                yield _sse(
                    "step",
                    {
                        "step": "revising",
                        "status": "done",
                        "message": f"[Planner Round {round_num + 1}] 定向修正完成，进入复评。",
                    },
                )
                # 反思修正稿生成后、Critic 复评前：重新解析坐标与路线跨度
                yield _sse(
                    "step",
                    {
                        "step": "geocoding",
                        "status": "running",
                        "message": "正在解析景点坐标并校验路线跨度...",
                    },
                )
                try:
                    final = await enrich_itinerary_coords(final)
                except Exception:
                    pass
                yield _sse(
                    "step",
                    {
                        "step": "geocoding",
                        "status": "done",
                        "message": "[GeoResolver] 已完成修正稿坐标解析与每日路线跨度计算。",
                    },
                )
                round_num += 1
        except Exception as exc:
            yield _sse("error", {"message": f"反思评审/修正失败：{exc}"})
            return

        yield _sse(
            "step",
            {
                "step": "enriching_images",
                "status": "running",
                "message": "[ImageResolver] 正在为行程封面与核心活动匹配实景配图...",
            },
        )
        try:
            final = await enrich_itinerary_images(final)
        except Exception:
            pass
        activity_count = sum(len(d.activities) for d in final.days)
        yield _sse(
            "step",
            {
                "step": "enriching_images",
                "status": "done",
                "message": f"[ImageResolver] 已完成封面与 {activity_count} 个活动的实景配图回填。",
            },
        )

        yield _sse(
            "step",
            {
                "step": "saving",
                "status": "running",
                "message": "[Storage] 正在写入 SQLite（trips、itinerary_versions、chat_messages）...",
            },
        )
        try:
            trip_id = f"trip-{uuid4().hex[:12]}"
            first_score = critiques[0].overall_score if critiques else 0
            last_score = critiques[-1].overall_score if critiques else 0
            if len(critiques) > 1:
                summary = (
                    f"v1 反思自纠错终稿（Round 1 评分 {first_score:.1f} → Round {critiques[-1].round} "
                    f"{last_score:.1f}）"
                )
            else:
                summary = f"v1 初稿生成（终评 {last_score:.1f}/10）"
            db.create_trip(
                trip_id=trip_id,
                itinerary=final,
                constraints=req.model_dump(),
                research_sources=sources or [],
                critique_logs=critiques,
                initial_change_summary=summary,
            )
            assistant_text = (
                f"已为您完成「{final.trip_title}」的联网调研与双层反思优化！"
                f"共提取 {len(sources or [])} 条调研来源，经过 {len(critiques)} 轮评审，"
                f"终评 {last_score:.1f}/10，预估总花费 ¥{final.estimated_total_cost:,.0f}。"
                "您可以直接在右侧提出任何局部修改意见。"
            )
            db.add_chat_message(trip_id, "assistant", assistant_text, related_version=1)
            detail = db.get_trip(trip_id)
            if detail is None:
                yield _sse("error", {"message": "行程落盘后读取失败"})
                return
            yield _sse(
                "step",
                {
                    "step": "saving",
                    "status": "done",
                    "message": f"[Storage] 已落盘并生成版本栈 v1，trip_id={trip_id}",
                },
            )
            yield _sse(
                "final",
                {"trip_id": trip_id, "version_num": 1, "trip": detail.model_dump(mode="json")},
            )
        except Exception as exc:
            yield _sse("error", {"message": f"行程保存失败：{exc}"})
            return
    except Exception as exc:  # pragma: no cover - 兜底防止流异常中断
        yield _sse("error", {"message": f"生成流程异常：{exc}"})


async def refine_trip_stream(
    trip_id: str,
    message: str,
    api_key: Optional[str] = None,
) -> AsyncIterator[str]:
    """POST /api/trips/{trip_id}/refine 的 SSE 事件流：step → final / error。"""
    try:
        yield _sse(
            "step",
            {"step": "refining", "status": "running", "message": "[Planner] 正在根据您的指令局部重排行程..."},
        )
        detail = db.get_trip(trip_id)
        if detail is None:
            yield _sse("error", {"message": f"行程不存在：{trip_id}"})
            return

        profile = db.get_profile()
        try:
            client = create_deepseek_client(api_key)
        except Exception as exc:
            yield _sse("error", {"message": str(exc)})
            return

        try:
            new_itinerary, change_summary, assistant_reply, is_itinerary_change = await asyncio.to_thread(
                refine_itinerary, client, detail.itinerary, profile, detail.chat_messages, message
            )
        except Exception as exc:
            yield _sse("error", {"message": f"局部微调失败：{exc}"})
            return

        suggested: list[SuggestedMemory] = []
        try:
            suggested = await asyncio.to_thread(extract_candidate_memories, client, message, profile) or []
        except Exception:
            suggested = []

        try:
            db.add_chat_message(trip_id, "user", message, related_version=detail.current_version)
            if not is_itinerary_change:
                db.add_chat_message(trip_id, "assistant", assistant_reply, related_version=None)
                yield _sse(
                    "step",
                    {
                        "step": "refining",
                        "status": "done",
                        "message": "[Storage] 该请求未涉及行程调整，行程保持不变，未生成新版本。",
                    },
                )
                yield _sse(
                    "final",
                    {
                        "trip_id": trip_id,
                        "version_num": detail.current_version,
                        "is_itinerary_change": False,
                        "change_summary": "",
                        "assistant_reply": assistant_reply,
                        "itinerary": detail.itinerary.model_dump(mode="json"),
                        "suggested_memories": [m.model_dump() for m in suggested],
                    },
                )
                return
            # 局部微调后仅对新增或缺失坐标的活动解析坐标，并重算每日跨度
            yield _sse(
                "step",
                {
                    "step": "geocoding",
                    "status": "running",
                    "message": "正在解析景点坐标并校验路线跨度...",
                },
            )
            try:
                new_itinerary = await enrich_itinerary_coords(new_itinerary)
            except Exception:
                pass
            yield _sse(
                "step",
                {
                    "step": "geocoding",
                    "status": "done",
                    "message": "[GeoResolver] 已完成新增/缺失活动坐标解析与路线跨度计算。",
                },
            )
            new_version = db.add_version(
                trip_id=trip_id,
                itinerary=new_itinerary,
                critique_logs=detail.critique_logs,
                change_summary=change_summary,
            )
            db.add_chat_message(trip_id, "assistant", assistant_reply, related_version=new_version)
            yield _sse(
                "step",
                {
                    "step": "refining",
                    "status": "done",
                    "message": f"[Storage] 已生成新版本 v{new_version}：{change_summary}",
                },
            )
            yield _sse(
                "final",
                {
                    "trip_id": trip_id,
                    "version_num": new_version,
                    "is_itinerary_change": True,
                    "change_summary": change_summary,
                    "assistant_reply": assistant_reply,
                    "itinerary": new_itinerary.model_dump(mode="json"),
                    "suggested_memories": [m.model_dump() for m in suggested],
                },
            )
        except Exception as exc:
            yield _sse("error", {"message": f"微调保存失败：{exc}"})
            return
    except Exception as exc:  # pragma: no cover
        yield _sse("error", {"message": f"局部微调异常：{exc}"})


def _resolve_place_context(detail: Any, req: PlaceQuestionRequest):
    """定位被咨询的那一站（按指定版本，缺省当前版本）；找不到时抛 LookupError。"""
    version_num = req.version_num if req.version_num is not None else detail.current_version
    version = next((v for v in detail.versions if v.version_num == version_num), None)
    itinerary = version.itinerary if version is not None else None
    if itinerary is None and version_num == detail.current_version:
        itinerary = detail.itinerary
    if itinerary is None:
        raise LookupError(f"版本 v{version_num} 不存在")

    day = next((d for d in itinerary.days if d.day == req.day), None)
    if day is None:
        raise LookupError(f"第 {req.day} 天不在该版本行程中")
    if req.activity_index < 0 or req.activity_index >= len(day.activities):
        raise LookupError("该日程下没有对应的活动，请刷新页面后重试")
    return version_num, itinerary, day, day.activities[req.activity_index]


async def ask_place_question(
    trip_id: str,
    req: PlaceQuestionRequest,
    api_key: Optional[str] = None,
) -> PlaceQuestionResponse:
    """POST /api/trips/{trip_id}/place-qa 的业务逻辑（只读旁路，绝不改行程）。

    数据流：读取指定版本的行程 → 只取被问的那一站作为上下文 → 调用地点咨询 Agent
    → 仅写入独立的 place_qa_messages 表 → 返回 answer。
    全程不调用 refine_itinerary / add_version / set_current_version / add_chat_message，
    也不提取长期偏好，因此行程、版本栈、微调对话与长期记忆都保持不变。
    """
    detail = db.get_trip(trip_id)
    if detail is None:
        raise LookupError("行程不存在")
    question = (req.question or "").strip()
    if not question:
        raise ValueError("问题不能为空")

    version_num, itinerary, day, activity = _resolve_place_context(detail, req)
    history = [
        m
        for m in db.list_place_qa_messages(trip_id)
        if m.version_num == version_num
        and m.day == req.day
        and m.activity_index == req.activity_index
        and m.activity_name == activity.name
    ]
    client = create_deepseek_client(api_key)
    result = await asyncio.to_thread(
        generate_place_answer,
        client,
        trip_title=itinerary.trip_title,
        destination=itinerary.destination,
        total_days=len(itinerary.days),
        day=day,
        activity=activity,
        activity_order=req.activity_index,
        history=history,
        question=question,
    )
    answer = str((result or {}).get("answer") or "").strip()
    if not answer:
        raise RuntimeError("地点咨询没有返回有效答复，请稍后重试")
    sources = (result or {}).get("sources") or []

    saved = db.add_place_qa_message(
        trip_id=trip_id,
        version_num=version_num,
        day=req.day,
        activity_index=req.activity_index,
        activity_name=activity.name,
        question=question,
        answer=answer,
        sources=sources,
    )
    return PlaceQuestionResponse(
        trip_id=trip_id,
        version_num=version_num,
        current_version=detail.current_version,
        day=req.day,
        activity_index=req.activity_index,
        activity_name=activity.name,
        question=question,
        answer=answer,
        sources=saved.sources,
        itinerary_changed=False,
        message=saved,
    )
