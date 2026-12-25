"""Base interface for pluggable real-time speaking engines."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict

EmitFn = Callable[[Dict[str, Any]], Awaitable[None]]


@dataclass
class EngineConfig:
    scenario_id: str
    scenario_title: str
    custom_scenario: str
    difficulty: str
    system_prompt: str
    starter: str
    continuous: bool = True


class BaseVoiceEngine(ABC):
    """Unified async lifecycle for all speaking engines."""

    name: str = "base"
    native_audio: bool = False

    def __init__(self, config: EngineConfig, emit: EmitFn) -> None:
        self.config = config
        self.emit = emit
        self.closed = False

    @abstractmethod
    async def start(self) -> None:
        """Connect to the upstream provider and kick off the session."""

    @abstractmethod
    async def send_audio_pcm(self, b64_pcm_16k: str) -> None:
        """Forward a chunk of base64-encoded 16kHz 16-bit mono PCM audio."""

    @abstractmethod
    async def send_user_text(self, text: str) -> None:
        """Send a user utterance as text (used by DeepSeek mode & text fallback)."""

    @abstractmethod
    async def request_repeat_shadow(
        self,
        sentence: str,
        slow: bool = True,
        with_feedback: bool = True,
    ) -> None:
        """Ask the partner to repeat a specific sentence for shadowing practice."""

    @abstractmethod
    async def interrupt(self) -> None:
        """Cancel/interrupt current AI output if supported."""

    @abstractmethod
    async def close(self) -> None:
        """Cleanly close upstream sessions and background tasks."""
