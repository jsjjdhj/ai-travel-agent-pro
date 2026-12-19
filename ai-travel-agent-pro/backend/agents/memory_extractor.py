# 对话长期偏好提取器
from __future__ import annotations

from typing import Any, List

from agents.llm_client import call_json_model
from schemas import SuggestedMemory, UserProfile


ALLOWED_FIELDS = {"dietary_prefs", "default_pace", "interests", "dislikes"}


def _already_exists(profile: UserProfile, field: str, value: str) -> bool:
    if field == "dietary_prefs":
        return value in (profile.dietary_prefs or "")
    if field == "default_pace":
        return value == (profile.default_pace or "")
    if field == "interests":
        return value in (profile.interests or [])
    if field == "dislikes":
        return value in (profile.dislikes or [])
    return False


def extract_candidate_memories(client: Any, message: str, profile: UserProfile) -> List[SuggestedMemory]:
    """从用户微调话语中提炼可存入长期记忆的候选偏好。失败时静默返回空列表。"""
    system_prompt = (
        "你是长期偏好提取器。请判断用户这句话中是否表达了可跨会话复用的长期旅行偏好，"
        "而不是仅针对本次行程的一次性修改。\n"
        "只输出合法 JSON 对象：\n"
        '{"memories": [{"field": "dietary_prefs|default_pace|interests|dislikes", "value": "简洁中文标签", "reason": "提取理由"}]}\n'
        "如果没有可复用偏好，返回 {\"memories\": []}。不要输出 Markdown 代码块。"
    )
    user_prompt = (
        f"用户画像（已有偏好）：{profile.model_dump_json()}\n"
        f"用户本次发言：{message}\n"
        "请提炼候选长期偏好。"
    )
    try:
        obj = call_json_model(client, system_prompt, user_prompt, temperature=0.1)
        raw_items = obj.get("memories") if isinstance(obj.get("memories"), list) else []
        result: List[SuggestedMemory] = []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            field = str(item.get("field") or "").strip()
            value = str(item.get("value") or "").strip()
            reason = str(item.get("reason") or "").strip()
            if field not in ALLOWED_FIELDS or not value:
                continue
            if _already_exists(profile, field, value):
                continue
            result.append(SuggestedMemory(field=field, value=value, reason=reason))
        return result
    except Exception:
        return []
