"""Side-channel English expression polishing coach (DeepSeek / Qwen / Gemini)."""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List

import httpx
from google import genai

from .config import get_env

COACH_SYSTEM_PROMPT = """You are an expert, supportive spoken English coach for Chinese learners.
Given a user's spoken English utterance and its recent conversation context:
1. Understand what the user truly intended to say (even if there are grammar mistakes, Chinglish, or ASR hiccups).
2. Provide TWO upgraded English ways to express the exact same meaning in this context:
   - "natural": How a native speaker would casually and naturally say it in spoken conversation.
   - "standard": A slightly clearer, well-structured, polished or professional way to say it.
3. Give 2-3 concise, practical Chinese tips explaining the key improvements (vocabulary, collocation, grammar, or tone).

Return STRICT JSON only (no markdown fences) with this exact schema:
{
  "intent_zh": "一句话准确概括用户原本想表达的意思（中文）",
  "natural": {
    "en": "Most natural native spoken expression",
    "note_zh": "简短说明为什么这样说更地道"
  },
  "standard": {
    "en": "Clear, standard, polished expression",
    "note_zh": "简短说明适用语境与亮点"
  },
  "tips_zh": [
    "要点 1（简洁明了）",
    "要点 2（简洁明了）"
  ]
}"""


def _build_user_prompt(
    user_sentence: str,
    context: List[Dict[str, str]],
    scenario_title: str = "",
) -> str:
    ctx_lines = []
    for item in context[-6:]:
        role = "AI" if item.get("role") == "assistant" else "User"
        text = (item.get("text") or "").strip()
        if text:
            ctx_lines.append(f"{role}: {text}")
    ctx_block = "\n".join(ctx_lines) if ctx_lines else "(No prior context)"
    return (
        f"Scenario: {scenario_title or 'Everyday English conversation'}\n"
        f"Recent dialogue:\n{ctx_block}\n\n"
        f"Target user utterance to polish:\n\"{user_sentence.strip()}\""
    )


def _extract_json(raw: str) -> Dict[str, Any]:
    cleaned = raw.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
        if match:
            return json.loads(match.group(0))
        return {
            "intent_zh": "已收到你的表达，以下为优化建议：",
            "natural": {"en": cleaned, "note_zh": "口语推荐表达"},
            "standard": {"en": cleaned, "note_zh": "标准表达"},
            "tips_zh": ["模型返回未严格匹配 JSON，已直接展示文本建议。"],
        }


async def _call_openai_compat(
    base_url: str,
    api_key: str,
    model: str,
    user_prompt: str,
) -> str:
    url = base_url.rstrip("/") + "/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": model,
        "temperature": 0.4,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": COACH_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
    }
    async with httpx.AsyncClient(timeout=40.0) as client:
        resp = await client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        data = resp.json()
        return data["choices"][0]["message"]["content"]


async def _call_gemini(api_key: str, model: str, user_prompt: str) -> str:
    client = genai.Client(api_key=api_key)
    interaction = await client.aio.interactions.create(
        model=model,
        system_instruction=COACH_SYSTEM_PROMPT,
        input=user_prompt,
        store=False,
    )
    return interaction.output_text or ""


def resolve_coach_provider(requested: str | None = None) -> str:
    """Pick requested coach provider if configured, else fallback to any configured key."""
    order = []
    if requested in {"deepseek", "qwen", "gemini"}:
        order.append(requested)
    for fallback in ("deepseek", "qwen", "gemini"):
        if fallback not in order:
            order.append(fallback)

    key_map = {
        "deepseek": "DEEPSEEK_API_KEY",
        "qwen": "DASHSCOPE_API_KEY",
        "gemini": "GEMINI_API_KEY",
    }
    for provider in order:
        if get_env(key_map[provider]):
            return provider
    raise RuntimeError("未检测到可用的 API Key，请先在 .env 中至少配置 DeepSeek、通义千问或 Gemini 的 Key。")


async def polish_expression(
    user_sentence: str,
    context: List[Dict[str, str]],
    scenario_title: str = "",
    provider: str | None = None,
) -> Dict[str, Any]:
    """Analyze user's spoken English sentence and return idiomatic + standard rewrites."""
    chosen = resolve_coach_provider(provider)
    user_prompt = _build_user_prompt(user_sentence, context, scenario_title)

    if chosen == "deepseek":
        raw = await _call_openai_compat(
            base_url=get_env("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1"),
            api_key=get_env("DEEPSEEK_API_KEY"),
            model=get_env("DEEPSEEK_MODEL", "deepseek-chat"),
            user_prompt=user_prompt,
        )
    elif chosen == "qwen":
        raw = await _call_openai_compat(
            base_url=get_env("QWEN_TEXT_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1"),
            api_key=get_env("DASHSCOPE_API_KEY"),
            model=get_env("QWEN_TEXT_MODEL", "qwen-plus"),
            user_prompt=user_prompt,
        )
    else:
        raw = await _call_gemini(
            api_key=get_env("GEMINI_API_KEY"),
            model=get_env("GEMINI_TEXT_MODEL", "gemini-helium"),
            user_prompt=user_prompt,
        )

    parsed = _extract_json(raw)
    parsed["provider"] = chosen
    return parsed
