# 行程初稿生成、反思修正、多轮局部微调
from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from pydantic import ValidationError

from agents.llm_client import call_json_model
from schemas import CritiqueReport, ItineraryData, TripRequest, UserProfile


WORDING_RULES = (
    "文案长度硬约束（必须严格遵守，避免文字墙，任何字段都不得超长）：\n"
    "- weather_and_tips：控制在 60~80 字以内，只写气温穿搭 + 1~2 条最关键的预约/避坑提醒；\n"
    "- description：控制在 25~40 字以内，用一句话点出核心体验；\n"
    "- transport_tip：控制在 25 字以内，只写交通方式与大致耗时，不要把门票政策塞进交通贴士；\n"
    "- backup_plan：控制在 25 字以内，用一句话给出替代去处。"
)

IMAGE_QUERY_RULES = (
    "配图检索词硬约束（必须严格遵守，提升图片召回质量）：\n"
    "- cover_image_query：必须是 2~3 个英文单词的城市名或核心地标名（如 \"Tokyo Station\"、"
    "\"Copenhagen Nyhavn\"、\"Dali Erhai\"），严禁输出长句，禁止包含 with、view、night、winter、"
    "summer、illumination、scenery、landscape、photo 等修饰词；\n"
    "- image_query：必须是具体景点或菜系的简短实体名（2~4 词以内），不带括号、副标题或营销描述。"
)

SCHEMA_HINT = """输出 JSON 结构（严格遵守字段名）：
{
  "trip_title": "目的地 + 天数 + 风格标题",
  "destination": "目的地",
  "start_date": "YYYY-MM-DD",
  "num_days": 天数数字,
  "budget_limit": 预算数字,
  "estimated_total_cost": 预估总花费数字,
  "cover_image_query": "2~3 个英文单词的城市名或核心地标名（如 Tokyo Station、Copenhagen Nyhavn、Dali Erhai，禁止长句与修饰词）",
  "weather_and_tips": "当季气候与出行贴士",
  "budget_breakdown": {
    "accommodation": 数字, "dining": 数字,
    "tickets_and_activities": 数字, "local_transport": 数字
  },
  "days": [
    {
      "day": 1,
      "date": "YYYY-MM-DD",
      "theme": "当日主题",
      "daily_cost": 当日花费数字,
      "activities": [
        {
          "time_slot": "09:30 - 12:00",
          "name": "活动名称",
          "district": "片区",
          "category": "culture|sightseeing|dining|leisure|nature|transport|shopping 之一",
          "estimated_cost": 数字,
          "transport_tip": "交通贴士",
          "description": "活动说明",
          "backup_plan": "雨天/排队备选方案",
          "image_query": "具体景点/菜系的简短实体名（2~4 词以内，不带括号、副标题或营销描述）"
        }
      ],
      "accommodation": {"name": "住宿名称", "area": "片区", "estimated_cost": 数字}
    }
  ]
}"""


def _profile_text(profile: UserProfile) -> str:
    parts = []
    if profile.dietary_prefs:
        parts.append(f"饮食习惯：{profile.dietary_prefs}")
    if profile.default_pace:
        parts.append(f"默认节奏：{profile.default_pace}")
    if profile.interests:
        parts.append(f"兴趣主题：{'、'.join(profile.interests)}")
    if profile.dislikes:
        parts.append(f"雷区/不喜欢：{'、'.join(profile.dislikes)}")
    return "；".join(parts) or "无特殊长期偏好"


def _request_itinerary(
    client: Any,
    system_prompt: str,
    user_prompt: str,
    temperature: float = 0.4,
) -> ItineraryData:
    prompt = user_prompt
    last_error: Optional[Exception] = None
    for _ in range(2):
        obj = call_json_model(client, system_prompt, prompt, temperature=temperature)
        candidate = obj.get("itinerary") if isinstance(obj.get("itinerary"), dict) else obj
        try:
            return ItineraryData.model_validate(candidate)
        except ValidationError as exc:
            last_error = exc
            prompt = (
                user_prompt
                + "\n\n上次输出的 JSON 未通过 Pydantic 校验，请修正字段类型与必填项后重新输出完整 JSON：\n"
                + str(exc)[:1200]
            )
    raise RuntimeError(f"行程 JSON 校验失败：{last_error}")


def _fill_dates_and_days(itinerary: ItineraryData, req: TripRequest) -> None:
    try:
        base = datetime.strptime(req.start_date, "%Y-%m-%d")
    except Exception:
        base = None
    for idx, day in enumerate(itinerary.days):
        if not day.day:
            day.day = idx + 1
        if base is not None and not day.date:
            day.date = (base + timedelta(days=idx)).strftime("%Y-%m-%d")
        if day.accommodation is None:
            day.accommodation = None


def _apply_request_constraints(itinerary: ItineraryData, req: TripRequest, previous: Optional[ItineraryData] = None) -> ItineraryData:
    itinerary.destination = req.destination
    itinerary.start_date = req.start_date
    itinerary.num_days = req.num_days
    itinerary.budget_limit = req.budget_limit
    if not itinerary.trip_title:
        itinerary.trip_title = f"{req.destination} {req.num_days} 日之旅"
    _fill_dates_and_days(itinerary, req)

    if previous is not None:
        if not itinerary.cover_image:
            itinerary.cover_image = previous.cover_image
        if not itinerary.cover_image_query:
            itinerary.cover_image_query = previous.cover_image_query
        image_map = {
            act.name: (act.image_url, act.image_query)
            for day in previous.days
            for act in day.activities
            if act.name
        }
        for day in itinerary.days:
            for act in day.activities:
                if not act.image_url or not act.image_query:
                    prev_url, prev_query = image_map.get(act.name, ("", ""))
                    if not act.image_url:
                        act.image_url = prev_url
                    if not act.image_query:
                        act.image_query = prev_query
    return itinerary


def generate_draft_itinerary(
    client: Any,
    req: TripRequest,
    profile: UserProfile,
    research_summary: str,
) -> ItineraryData:
    system_prompt = (
        "你是资深旅行规划师。请基于联网调研结果与用户长期记忆生成结构化行程初稿。\n"
        "硬性要求：\n"
        "1. days 数量必须等于 num_days，日期从 start_date 起连续；\n"
        "2. estimated_total_cost 不得超过 budget_limit（允许最多 5% 浮动），budget_breakdown 各项之和应与总花费一致；\n"
        "3. 同一天活动按同片区地理聚类，减少跨区折返；\n"
        "4. 严格遵守用户长期记忆（忌口、雷区、节奏）；\n"
        "5. 每个主要室外活动提供具体的 backup_plan；\n"
        "6. 只输出一个合法 JSON 对象，不要输出 Markdown 代码块。\n\n"
        + WORDING_RULES
        + "\n\n"
        + IMAGE_QUERY_RULES
        + "\n\n"
        + SCHEMA_HINT
    )
    user_prompt = (
        f"出行需求：\n{req.model_dump_json()}\n\n"
        f"用户长期记忆：{_profile_text(profile)}\n\n"
        f"联网调研摘要：\n{research_summary}\n\n"
        "请输出完整行程初稿 JSON。"
    )
    itinerary = _request_itinerary(client, system_prompt, user_prompt, temperature=0.5)
    return _apply_request_constraints(itinerary, req)


def revise_itinerary(
    client: Any,
    req: TripRequest,
    profile: UserProfile,
    current: ItineraryData,
    critique: CritiqueReport,
) -> ItineraryData:
    system_prompt = (
        "你是资深旅行规划师，正在根据双层反思评审的缺陷清单对行程进行定向修正。\n"
        "要求：优先修复规则违规与 Critic 指出的问题，保持其他合理日程稳定，输出修正后的完整行程 JSON。\n"
        + WORDING_RULES
        + "\n\n"
        + IMAGE_QUERY_RULES
        + "\n只输出一个合法 JSON 对象，不要输出 Markdown 代码块。\n\n"
        + SCHEMA_HINT
    )
    user_prompt = (
        f"出行需求：\n{req.model_dump_json()}\n\n"
        f"用户长期记忆：{_profile_text(profile)}\n\n"
        f"当前行程 JSON：\n{json.dumps(current.model_dump(), ensure_ascii=False)}\n\n"
        f"本轮评审报告：\n{critique.model_dump_json()}\n\n"
        "请输出定向修正后的完整行程 JSON。"
    )
    itinerary = _request_itinerary(client, system_prompt, user_prompt, temperature=0.35)
    return _apply_request_constraints(itinerary, req, previous=current)


def refine_itinerary(
    client: Any,
    current: ItineraryData,
    profile: UserProfile,
    history: List[Any],
    message: str,
) -> Tuple[ItineraryData, str, str, bool]:
    history_lines = []
    for item in (history or [])[-6:]:
        role = item.get("role") if isinstance(item, dict) else getattr(item, "role", "user")
        content = item.get("content") if isinstance(item, dict) else getattr(item, "content", "")
        history_lines.append(f"{role}: {content}")
    history_text = "\n".join(history_lines) or "（暂无历史对话）"

    system_prompt = (
        "你是资深旅行规划师，只负责对“当前行程”做局部微调，不是通用问答助手。\n"
        "【第一步：先判定意图】判断用户本次发言是否属于对现有行程的调整请求"
        "（涉及景点、时段、餐饮、住宿、交通、预算、节奏、天数、偏好等）。\n"
        "【硬性约束，必须逐条遵守】\n"
        "1. 若发言与行程调整无关（写代码、算法题、写文章、翻译、数学题、常识问答、闲聊、角色扮演等）：\n"
        "   - is_itinerary_change 必须为 false；\n"
        "   - itinerary 必须原样返回当前行程 JSON，任何字段都不得增删改（包括描述、顺序、标点）；\n"
        '   - change_summary 必须为空字符串 ""；\n'
        "   - assistant_reply 不得回答该无关问题本身（禁止给出代码、解题过程或知识讲解），"
        "只用一两句话说明“我只负责当前行程的调整，无法处理该请求”，"
        "并列出 2~3 个可调整的示例（如更换景点、调整时段、压缩预算）；\n"
        "2. 若属于行程调整：is_itinerary_change 必须为 true，仅修改指令涉及的节点，"
        "禁止借机重写无关日期、活动或字段；\n"
        "3. 若指令过于模糊、无法确定要改哪天或哪个节点（例如仅“帮我优化一下”且无方向），"
        "is_itinerary_change 必须为 false，itinerary 原样返回，并在 assistant_reply 中追问具体想改哪天/哪个节点；\n"
        "4. change_summary 仅在 is_itinerary_change 为 true 时填写，须准确对应用户指令的实际改动，不超过 40 字；\n"
        "5. 修改后仍满足天数、日期、预算与长期记忆约束；\n"
        "6. 只输出一个合法 JSON 对象，结构为：\n"
        '{"is_itinerary_change": true/false, "itinerary": 完整行程JSON(与下方结构一致), '
        '"change_summary": "简短改动摘要（无改动时为空字符串）", "assistant_reply": "给用户的友好中文回复"}\n'
        "7. 不要输出 Markdown 代码块。\n\n"
        + WORDING_RULES
        + "\n\n"
        + IMAGE_QUERY_RULES
        + "\n\n"
        + SCHEMA_HINT
    )
    user_prompt = (
        f"当前行程 JSON：\n{json.dumps(current.model_dump(), ensure_ascii=False)}\n\n"
        f"用户长期记忆：{_profile_text(profile)}\n\n"
        f"最近对话历史：\n{history_text}\n\n"
        f"用户本次微调指令：{message}\n\n"
        "请先判定是否属于行程调整，再输出包含 is_itinerary_change、itinerary、change_summary、assistant_reply 的 JSON。"
    )

    obj = call_json_model(client, system_prompt, user_prompt, temperature=0.4)
    itinerary_obj = obj.get("itinerary") if isinstance(obj.get("itinerary"), dict) else obj
    try:
        new_itinerary = ItineraryData.model_validate(itinerary_obj)
    except ValidationError as exc:
        # 校验失败时带报错重试一次
        retry_prompt = (
            user_prompt
            + "\n\n上次输出的 itinerary 未通过 Pydantic 校验，请修正字段类型与必填项后重新输出：\n"
            + str(exc)[:1200]
        )
        obj = call_json_model(client, system_prompt, retry_prompt, temperature=0.3)
        itinerary_obj = obj.get("itinerary") if isinstance(obj.get("itinerary"), dict) else obj
        new_itinerary = ItineraryData.model_validate(itinerary_obj)

    # 保持原始约束字段与封面/图片稳定
    new_itinerary.destination = new_itinerary.destination or current.destination
    new_itinerary.start_date = new_itinerary.start_date or current.start_date
    new_itinerary.num_days = new_itinerary.num_days or current.num_days
    new_itinerary.budget_limit = current.budget_limit
    if not new_itinerary.cover_image:
        new_itinerary.cover_image = current.cover_image
    if not new_itinerary.cover_image_query:
        new_itinerary.cover_image_query = current.cover_image_query
    image_map = {
        act.name: (act.image_url, act.image_query)
        for day in current.days
        for act in day.activities
        if act.name
    }
    for day in new_itinerary.days:
        for act in day.activities:
            prev_url, prev_query = image_map.get(act.name, ("", ""))
            if not act.image_url:
                act.image_url = prev_url
            if not act.image_query:
                act.image_query = prev_query

    raw_flag = obj.get("is_itinerary_change")
    if isinstance(raw_flag, bool):
        is_change = raw_flag
    elif isinstance(raw_flag, str):
        is_change = raw_flag.strip().lower() in {"true", "1", "yes", "是"}
    else:
        is_change = True
    # 模型声称有改动但实际行程完全一致，同样视为未改动
    is_change = is_change and (new_itinerary.model_dump() != current.model_dump())

    if not is_change:
        # 与行程无关或无实际改动：强制回退为当前行程，不产生新版本
        new_itinerary = current.model_copy(deep=True)
        change_summary = ""
        assistant_reply = (
            str(obj.get("assistant_reply") or "").strip()
            or "我只负责当前行程的局部调整，暂时无法处理这个请求。你可以让我更换景点、调整时段或压缩预算。"
        )
        return new_itinerary, change_summary, assistant_reply, False

    change_summary = str(obj.get("change_summary") or "").strip() or "根据对话指令完成局部微调"
    assistant_reply = str(obj.get("assistant_reply") or "").strip() or change_summary
    return new_itinerary, change_summary, assistant_reply, True
