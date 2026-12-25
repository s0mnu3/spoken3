"""Configuration, scenario presets, and English speaking prompt builders."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent
load_dotenv(ROOT_DIR / ".env")


@dataclass(frozen=True)
class ScenarioPreset:
    id: str
    title: str
    subtitle: str
    icon: str
    role: str
    setting: str
    starter: str


SCENARIOS: List[ScenarioPreset] = [
    ScenarioPreset(
        id="casual_chat",
        title="日常闲聊",
        subtitle="Casual Small Talk",
        icon="💬",
        role="a friendly American friend catching up over the weekend",
        setting="Relaxed everyday chat about hobbies, movies, food, and recent life.",
        starter="Hey! How's your week been going so far?",
    ),
    ScenarioPreset(
        id="coffee_shop",
        title="咖啡馆点单",
        subtitle="Coffee Shop & Dining",
        icon="☕",
        role="a warm barista at a busy specialty coffee shop in Seattle",
        setting="Ordering drinks, customizing milk/sugar/size, and making brief small talk.",
        starter="Hi there! Welcome in. What can I get started for you today?",
    ),
    ScenarioPreset(
        id="job_interview",
        title="英文面试",
        subtitle="Job Interview",
        icon="💼",
        role="a supportive yet professional hiring manager conducting an English interview",
        setting="Discussing background, past projects, problem-solving, and career goals.",
        starter="Thanks for taking the time to speak with me today. Could you start by telling me a bit about yourself?",
    ),
    ScenarioPreset(
        id="work_standup",
        title="职场会议汇报",
        subtitle="Tech & Work Standup",
        icon="💻",
        role="a senior teammate in an international product & engineering team",
        setting="Daily standup updates, discussing blockers, timelines, and design trade-offs.",
        starter="Morning! Ready to share a quick update on what you've been working on?",
    ),
    ScenarioPreset(
        id="travel_hotel",
        title="旅游与酒店",
        subtitle="Travel & Hotel",
        icon="✈️",
        role="a helpful hotel front-desk receptionist in London",
        setting="Check-in, room requests, local directions, and restaurant recommendations.",
        starter="Good afternoon! Welcome to the hotel. Are you checking in with us today?",
    ),
    ScenarioPreset(
        id="free_topic",
        title="自定义场景",
        subtitle="Custom Roleplay",
        icon="🎭",
        role="an adaptable English conversation partner",
        setting="Follow the user's custom scenario description closely.",
        starter="Hi! I'm ready whenever you are. Let's jump right in!",
    ),
]

SCENARIO_MAP: Dict[str, ScenarioPreset] = {s.id: s for s in SCENARIOS}

DIFFICULTY_GUIDANCE: Dict[str, str] = {
    "beginner": (
        "Use clear, simple everyday English with short sentences (1-2 sentences per turn). "
        "Speak at a slightly slower, patient pace and avoid rare idioms."
    ),
    "intermediate": (
        "Use natural conversational English (2-3 sentences per turn) with common phrasal verbs "
        "and everyday expressions. Keep the flow lively and encouraging."
    ),
    "advanced": (
        "Speak like a native English speaker with rich idiomatic phrasing, natural nuance, "
        "and realistic conversational rhythm (2-3 sentences per turn)."
    ),
}


def get_env(key: str, default: str = "") -> str:
    return os.getenv(key, default).strip()


def apply_proxy_env() -> None:
    """Propagate HTTP_PROXY / HTTPS_PROXY if explicitly configured in .env."""
    http_proxy = get_env("HTTP_PROXY")
    https_proxy = get_env("HTTPS_PROXY")
    if http_proxy:
        os.environ["HTTP_PROXY"] = http_proxy
        os.environ["http_proxy"] = http_proxy
    if https_proxy:
        os.environ["HTTPS_PROXY"] = https_proxy
        os.environ["https_proxy"] = https_proxy


apply_proxy_env()


def get_engine_availability() -> Dict[str, Dict[str, object]]:
    """Report which engines have API keys configured (never exposes raw keys)."""
    return {
        "gemini": {
            "label": "Gemini Live",
            "tag": "原生语音",
            "configured": bool(get_env("GEMINI_API_KEY")),
            "model": get_env("GEMINI_LIVE_MODEL", "gemini-live-1"),
            "native_audio": True,
        },
        "qwen": {
            "label": "通义千问 Omni",
            "tag": "国内直连·原生语音",
            "configured": bool(get_env("DASHSCOPE_API_KEY")),
            "model": get_env("QWEN_REALTIME_MODEL", "qwen-omni-turbo-realtime"),
            "native_audio": True,
        },
        "deepseek": {
            "label": "DeepSeek",
            "tag": "文本对话+语音合成",
            "configured": bool(get_env("DEEPSEEK_API_KEY")),
            "model": get_env("DEEPSEEK_MODEL", "deepseek-chat"),
            "native_audio": False,
        },
    }


def build_roleplay_system_prompt(
    scenario_id: str,
    custom_scenario: str = "",
    difficulty: str = "intermediate",
) -> str:
    preset = SCENARIO_MAP.get(scenario_id, SCENARIO_MAP["casual_chat"])
    diff_text = DIFFICULTY_GUIDANCE.get(difficulty, DIFFICULTY_GUIDANCE["intermediate"])

    if scenario_id == "free_topic" and custom_scenario.strip():
        scene_block = f"Custom Scenario & Role:\n{custom_scenario.strip()}"
    else:
        extra = f"\nAdditional user instructions: {custom_scenario.strip()}" if custom_scenario.strip() else ""
        scene_block = (
            f"Role: You are {preset.role}.\n"
            f"Scenario: {preset.setting}{extra}"
        )

    return (
        "You are an immersive English speaking practice partner.\n"
        f"{scene_block}\n\n"
        "Conversation Rules:\n"
        "- Always respond in natural SPOKEN English only (never output markdown, bullet lists, emojis, or stage directions).\n"
        f"- {diff_text}\n"
        "- Stay strictly in character to make the roleplay feel realistic and engaging.\n"
        "- Keep replies concise (usually 1-3 short spoken sentences) and end naturally so the user has room to speak.\n"
        "- Do NOT interrupt the flow with unsolicited grammar lectures unless the user explicitly asks for feedback or shadowing.\n"
        "- If the user asks you to repeat a sentence slowly for shadowing, speak that sentence clearly and slowly, "
        "then listen to their attempt and give brief, encouraging pronunciation feedback before returning to the roleplay."
    )
