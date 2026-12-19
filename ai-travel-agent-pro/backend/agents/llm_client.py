# DeepSeek 客户端封装 + JSON 解析重试工具
from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, List, Optional

from openai import OpenAI

DEEPSEEK_BASE_URL = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
DEEPSEEK_MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek-flash")
DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY", "")


def create_deepseek_client(api_key: Optional[str] = None) -> OpenAI:
    key = (api_key or "").strip() or (DEEPSEEK_API_KEY or "").strip()
    if not key:
        raise ValueError("未配置 DeepSeek API Key，请在页面右侧「API & 后端设置」中填写，或在 backend/.env 中配置 DEEPSEEK_API_KEY。")
    return OpenAI(api_key=key, base_url=DEEPSEEK_BASE_URL)


def parse_json_object(text: str) -> Dict[str, Any]:
    """解析模型输出的 JSON 对象，自动剥离 Markdown 代码块与前后说明文字。"""
    if not text:
        raise ValueError("模型返回内容为空")
    raw = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", raw, re.DOTALL)
    if fence:
        raw = fence.group(1).strip()
    try:
        data = json.loads(raw)
    except Exception:
        start = raw.find("{")
        end = raw.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise ValueError(f"无法从模型输出中解析 JSON：{raw[:200]}")
        data = json.loads(raw[start : end + 1])
    if not isinstance(data, dict):
        raise ValueError("模型输出的 JSON 顶层必须是对象")
    return data


def call_chat(
    client: OpenAI,
    messages: List[Dict[str, str]],
    temperature: float = 0.4,
    tools: Optional[List[Dict[str, Any]]] = None,
    response_format: Optional[Dict[str, Any]] = None,
):
    kwargs: Dict[str, Any] = {
        "model": DEEPSEEK_MODEL,
        "messages": messages,
        "temperature": temperature,
    }
    if tools:
        kwargs["tools"] = tools
    if response_format:
        kwargs["response_format"] = response_format
    try:
        return client.chat.completions.create(**kwargs)
    except TypeError:
        kwargs.pop("response_format", None)
        return client.chat.completions.create(**kwargs)


def call_json_model(
    client: OpenAI,
    system_prompt: str,
    user_prompt: str,
    temperature: float = 0.3,
    retries: int = 1,
) -> Dict[str, Any]:
    """调用 JSON 模式并解析；解析/校验失败时带报错信息重试。"""
    messages: List[Dict[str, str]] = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]
    last_error: Optional[Exception] = None
    for _ in range(retries + 1):
        try:
            response = call_chat(
                client,
                messages,
                temperature=temperature,
                response_format={"type": "json_object"},
            )
            content = response.choices[0].message.content or ""
            return parse_json_object(content)
        except (ValueError, json.JSONDecodeError) as exc:
            last_error = exc
            messages.append(
                {
                    "role": "user",
                    "content": f"上次输出无法通过解析或校验：{exc}。请严格只输出合法 JSON 对象，不要包含 Markdown 代码块。",
                }
            )
    raise RuntimeError(f"模型 JSON 输出解析失败：{last_error}")
