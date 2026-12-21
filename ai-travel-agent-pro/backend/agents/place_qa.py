"""地点细节咨询 Agent（只读旁路）。

用户针对当前行程中某一站（某个具体地点）提出停车、开放/闭馆时间、预约等细节问题。
该 Agent 只读取这一站的上下文并给出出行建议，不产出行程 JSON，因此不会被任何
生成/微调/版本写入流程调用；它的产出只进入独立的 place_qa_messages 表。
"""
from __future__ import annotations

from typing import Any, Dict, List

from agents.llm_client import call_chat
from agents.researcher import _extract_sources
from schemas import Activity, DayPlan

PLACE_QA_SYSTEM_PROMPT = (
    "你是「地点细节咨询」助手。用户正在查看一份已经确定的旅行行程，并针对其中一站的地点提问。\n"
    "你的唯一任务是：围绕这一站的地点信息，回答与到访该地点相关的实用细节，"
    "例如停车、开放/闭馆时间、预约与门票、怎么去、无障碍设施、周边餐饮口味、拍照时段等。\n"
    "【硬性规则，必须逐条遵守】\n"
    "1. 只回答这一个地点 / 这一站安排的问题，不要重新规划行程，不要提出替换、删改、调序、"
    "改时间、改预算的修改方案，更不要声称已经修改了任何安排。\n"
    "2. 如果用户要求你调整行程（例如把这一站换成别的地方、改时间、取消、压缩预算、换餐厅等），"
    "不要执行，也不要给出修改后的行程；只用一两句话说明「地点咨询不会修改行程」，"
    "并建议用户改用右侧的「AI 行程微调助手」。\n"
    "3. 涉及开放/闭馆时间、票价、停车、预约等实时信息时，请优先使用 deepseek_web_search 联网核实，"
    "并在答案中提醒信息可能变动、以官方最新公告为准。若搜索不可用或查不到可靠结果，"
    "必须明确说明「未核实到最新信息」，再给出通用建议，禁止编造具体的时刻、价格或预约规则。\n"
    "4. 用简体中文回答：先用一句话给出直接结论，再按需列出 2~4 条要点（用「- 」开头），"
    "总字数控制在 200 字以内。不要输出 Markdown 标题或代码块。\n"
    "5. 只围绕指定地点作答，不要长篇泛谈整个目的地。"
)


def _history_text(history: List[Any]) -> str:
    lines: List[str] = []
    for item in (history or [])[-6:]:
        if isinstance(item, dict):
            question = str(item.get("question") or "")
            answer = str(item.get("answer") or "")
        else:
            question = str(getattr(item, "question", "") or "")
            answer = str(getattr(item, "answer", "") or "")
        if question or answer:
            lines.append(f"用户：{question}\n助手：{answer}")
    return "\n\n".join(lines) or "（这是该地点的第一次咨询）"


def build_place_qa_messages(
    *,
    trip_title: str,
    destination: str,
    total_days: int,
    day: DayPlan,
    activity: Activity,
    activity_order: int,
    history: List[Any],
    question: str,
) -> List[Dict[str, str]]:
    """构造地点咨询的消息列表（独立于 /refine 的对话历史）。"""
    context = (
        f"行程：{trip_title}（目的地：{destination}，共 {total_days} 天）\n"
        f"当前询问对象：Day {day.day}（{day.date}，当日主题：{day.theme}）的第 {activity_order + 1} 站\n"
        f"- 安排名称：{activity.name}\n"
        f"- 时段：{activity.time_slot}\n"
        f"- 片区 / 地址区域：{activity.district}\n"
        f"- 类别：{activity.category}\n"
        f"- 参考花费：¥{activity.estimated_cost}\n"
        f"- 安排说明：{activity.description}\n"
        f"- 交通贴士：{activity.transport_tip}\n"
        f"- 雨天 / 排队备选：{activity.backup_plan}"
    )
    user_prompt = (
        f"{context}\n\n"
        f"该地点之前的咨询记录（仅用于理解上下文，不是行程修改指令）：\n{_history_text(history)}\n\n"
        f"用户本次问题：{question}\n\n"
        "请只回答这一站地点的细节；再次强调：不要修改行程，也不要给出修改后的行程。"
    )
    return [
        {"role": "system", "content": PLACE_QA_SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
    ]


def generate_place_answer(
    client: Any,
    *,
    trip_title: str,
    destination: str,
    total_days: int,
    day: DayPlan,
    activity: Activity,
    activity_order: int,
    history: List[Any],
    question: str,
) -> Dict[str, Any]:
    """调用模型回答单一地点的细节问题，返回 {answer, sources}。

    注意：该函数没有 itinerary 入参，也不返回 ItineraryData，从设计上避免改动行程。
    """
    messages = build_place_qa_messages(
        trip_title=trip_title,
        destination=destination,
        total_days=total_days,
        day=day,
        activity=activity,
        activity_order=activity_order,
        history=history,
        question=question,
    )
    try:
        response = call_chat(
            client, messages, temperature=0.35, tools=[{"type": "deepseek_web_search"}]
        )
    except Exception:
        # 与 Researcher 一致：部分兼容网关不支持 server tool 时退回普通问答。
        # 若为鉴权/网络问题，这次重试会继续抛出，由上层转成友好错误。
        response = call_chat(client, messages, temperature=0.35)

    message = response.choices[0].message
    content = (message.content or "").strip()
    if not content:
        raise RuntimeError("模型没有返回有效的地点咨询答复")

    sources: List[Dict[str, str]] = []
    seen = set()
    for src in _extract_sources(message):
        url = str(src.url or "").strip()
        if not url or url in seen:
            continue
        seen.add(url)
        sources.append({"title": src.title or url, "url": url})
        if len(sources) >= 4:
            break
    return {"answer": content, "sources": sources}
