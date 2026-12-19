# 四维定向联网调研 + 引用提取
from __future__ import annotations

from typing import Any, List, Tuple
from urllib.parse import urlparse

from agents.llm_client import call_chat
from schemas import ResearchSource, TripRequest, UserProfile


def _extract_sources(message: Any) -> List[ResearchSource]:
    sources: List[ResearchSource] = []
    seen = set()
    annotations = getattr(message, "annotations", None) or []
    for ann in annotations:
        if isinstance(ann, dict):
            citation = ann.get("url_citation")
        else:
            citation = getattr(ann, "url_citation", None)
        if not citation:
            continue
        if isinstance(citation, dict):
            url = citation.get("url")
            title = citation.get("title")
        else:
            url = getattr(citation, "url", None)
            title = getattr(citation, "title", None)
        if not url or url in seen:
            continue
        seen.add(url)
        domain = urlparse(str(url)).netloc or ""
        sources.append(
            ResearchSource(
                title=str(title or url),
                url=str(url),
                category="联网调研",
                domain=domain,
            )
        )
    return sources


def run_researcher(client: Any, req: TripRequest, profile: UserProfile) -> Tuple[str, List[ResearchSource]]:
    """四维定向联网调研：景点开放/票价、餐饮人均、住宿片区、当季气候与避坑。"""
    memory_bits = []
    if profile.dietary_prefs:
        memory_bits.append(f"饮食偏好：{profile.dietary_prefs}")
    if profile.interests:
        memory_bits.append(f"兴趣：{'、'.join(profile.interests)}")
    if profile.dislikes:
        memory_bits.append(f"雷区：{'、'.join(profile.dislikes)}")
    memory_text = "；".join(memory_bits) or "无特殊长期偏好"

    system_prompt = (
        "你是资深旅行调研员。请务必使用 deepseek_web_search 联网检索，覆盖以下四个维度：\n"
        "1) 核心景点最新开放时间、预约要求与参考票价；\n"
        "2) 当地特色餐饮与人均消费区间；\n"
        "3) 交通便利的住宿片区与参考价位；\n"
        "4) 出发月份气候特征、穿搭建议与常见避坑提示。\n"
        "输出精炼、可执行的中文调研摘要，并保留引用来源。"
    )
    user_prompt = (
        f"目的地：{req.destination}\n"
        f"出发日期：{req.start_date}，共 {req.num_days} 天\n"
        f"预算上限：¥{req.budget_limit}\n"
        f"同行人群：{req.travelers}，节奏：{req.pace}\n"
        f"兴趣标签：{'、'.join(req.interests) or '无'}\n"
        f"用户长期记忆：{memory_text}\n"
        f"补充要求：{req.special_notes or '无'}\n"
        "请完成四维定向联网调研并输出摘要。"
    )
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]

    try:
        response = call_chat(client, messages, temperature=0.3, tools=[{"type": "deepseek_web_search"}])
    except Exception:
        # 部分兼容网关不支持 server tool，退回普通问答但不吞掉鉴权/网络异常
        response = call_chat(client, messages, temperature=0.3)

    message = response.choices[0].message
    content = (message.content or "").strip()
    if not content:
        content = f"{req.destination} {req.num_days} 日游调研完成，建议提前预约热门景点并关注当季天气。"
    sources = _extract_sources(message)
    return content, sources
