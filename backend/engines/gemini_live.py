"""Google Gemini Live 1 (v1beta Live Interactions API) native audio engine."""

from __future__ import annotations

import asyncio
import base64
from typing import Any, Dict, Optional

from google import genai

from ..config import get_env
from .base import BaseVoiceEngine, EngineConfig, EmitFn


def _to_dict(obj: Any) -> Dict[str, Any]:
    if isinstance(obj, dict):
        return obj
    if hasattr(obj, "model_dump"):
        try:
            return obj.model_dump(exclude_none=True)
        except Exception:
            pass
    if hasattr(obj, "__dict__"):
        return {k: v for k, v in vars(obj).items() if v is not None}
    return {}


def _is_tiny_zero_pcm(b64_data: str) -> bool:
    """Filter tiny leading <=4-byte all-zero PCM chunks per Gemini Live best practices."""
    try:
        raw = base64.b64decode(b64_data)
    except Exception:
        return True
    return len(raw) == 0 or (len(raw) <= 4 and all(b == 0 for b in raw))


class GeminiLiveEngine(BaseVoiceEngine):
    name = "gemini"
    native_audio = True

    def __init__(self, config: EngineConfig, emit: EmitFn) -> None:
        super().__init__(config, emit)
        self.api_key = get_env("GEMINI_API_KEY")
        self.model = get_env("GEMINI_LIVE_MODEL", "gemini-live-1")
        self.voice = get_env("GEMINI_VOICE", "Fola")
        self._client: Optional[genai.Client] = None
        self._session_cm: Any = None
        self._session: Any = None
        self._recv_task: Optional[asyncio.Task] = None
        self._interaction_id: Optional[str] = None
        self._transcript_roles: Dict[str, str] = {}
        self._transcript_final: Dict[str, str] = {}
        self._transcript_interim: Dict[str, str] = {}

    async def start(self) -> None:
        if not self.api_key:
            raise RuntimeError("未配置 GEMINI_API_KEY，请先在 .env 中填写。")

        self._client = genai.Client(
            api_key=self.api_key,
            http_options={"api_version": "v1beta"},
        )

        try:
            interaction = await self._client.aio.interactions.create(
                model=self.model,
                store=False,
                system_instruction=self.config.system_prompt,
                generation_config={
                    "thinking_level": "minimal",
                    "speech_config": [{"voice": self.voice, "language": "en-US"}],
                },
                api_version="v1beta",
            )
            self._interaction_id = interaction.id
            self._session_cm = self._client.aio.interactions.connect(
                self._interaction_id,
                api_version="v1beta",
            )
            self._session = await self._session_cm.__aenter__()
        except Exception as exc:
            raise RuntimeError(f"连接 Gemini Live ({self.model}) 失败：{exc}") from exc

        self._recv_task = asyncio.create_task(self._receive_loop())
        await self.emit(
            {
                "type": "ready",
                "engine": self.name,
                "model": self.model,
                "native_audio": True,
            }
        )
        await self.emit({"type": "status", "state": "listening"})

        # Kick off the roleplay greeting automatically for zero-click immersion
        await self._session.send(
            {
                "event_type": "input",
                "content": [
                    {
                        "type": "text",
                        "text": (
                            "Start our English roleplay right now with a brief, natural "
                            "opening greeting in character (1-2 spoken sentences)."
                        ),
                    }
                ],
                "mode": "queue",
            }
        )

    async def send_audio_pcm(self, b64_pcm_16k: str) -> None:
        if self.closed or not self._session or not b64_pcm_16k:
            return
        try:
            await self._session.send(
                {
                    "event_type": "input.audio.append",
                    "data": b64_pcm_16k,
                }
            )
        except Exception:
            pass

    async def send_user_text(self, text: str) -> None:
        cleaned = text.strip()
        if not cleaned or self.closed or not self._session:
            return
        await self._session.send(
            {
                "event_type": "input",
                "content": [{"type": "text", "text": cleaned}],
                "mode": "immediate",
            }
        )

    async def request_repeat_shadow(
        self,
        sentence: str,
        slow: bool = True,
        with_feedback: bool = True,
    ) -> None:
        cleaned = sentence.strip()
        if not cleaned or self.closed or not self._session:
            return
        pace = "slowly and clearly" if slow else "clearly at a natural pace"
        if with_feedback:
            prompt = (
                f"Shadowing practice: Please repeat this exact English sentence {pace}: "
                f"\"{cleaned}\" Then wait for me to repeat it aloud, listen carefully to my "
                "pronunciation and intonation, and give me brief, encouraging feedback."
            )
        else:
            prompt = f"Please repeat this exact English sentence {pace}: \"{cleaned}\""

        await self.emit({"type": "interrupted"})
        await self._session.send(
            {
                "event_type": "input",
                "content": [{"type": "text", "text": prompt}],
                "mode": "immediate",
            }
        )

    async def interrupt(self) -> None:
        await self.emit({"type": "interrupted"})

    async def close(self) -> None:
        self.closed = True
        if self._recv_task and not self._recv_task.done():
            self._recv_task.cancel()
            try:
                await self._recv_task
            except asyncio.CancelledError:
                pass
        if self._session_cm is not None:
            try:
                if self._session is not None and hasattr(self._session, "complete"):
                    await self._session.complete()
            except Exception:
                pass
            try:
                await self._session_cm.__aexit__(None, None, None)
            except Exception:
                pass
            self._session_cm = None
            self._session = None

    async def _receive_loop(self) -> None:
        try:
            async for raw_event in self._session.receive():
                if self.closed:
                    break
                ev = _to_dict(raw_event)
                ev_type = ev.get("event_type") or getattr(raw_event, "event_type", "")

                if ev_type == "output.audio.start":
                    await self.emit({"type": "status", "state": "speaking"})

                elif ev_type == "output.audio.append":
                    data = ev.get("data") or getattr(raw_event, "data", "")
                    if data and not _is_tiny_zero_pcm(data):
                        await self.emit({"type": "status", "state": "speaking"})
                        await self.emit(
                            {
                                "type": "audio_pcm",
                                "data": data,
                                "sample_rate": 24000,
                            }
                        )

                elif ev_type in (
                    "output.transcript.start",
                    "output.transcript.delta",
                    "output.transcript.stop",
                ):
                    tid = (
                        ev.get("transcript_id")
                        or getattr(raw_event, "transcript_id", None)
                        or "gm-default"
                    )
                    source = ev.get("source") or getattr(raw_event, "source", None)
                    if source:
                        self._transcript_roles[tid] = (
                            "user" if source == "user" else "assistant"
                        )
                    role = self._transcript_roles.get(tid, "assistant")
                    text = ev.get("text") or getattr(raw_event, "text", "") or ""
                    t_type = ev.get("transcription_type") or getattr(
                        raw_event, "transcription_type", ""
                    )

                    if ev_type == "output.transcript.start":
                        self._transcript_final[tid] = ""
                        self._transcript_interim[tid] = ""

                    elif ev_type == "output.transcript.delta" and text:
                        if t_type == "interim":
                            self._transcript_interim[tid] = text
                        else:
                            self._transcript_final[tid] = (
                                self._transcript_final.get(tid, "") + text
                            )
                            self._transcript_interim[tid] = ""

                        combined = (
                            self._transcript_final.get(tid, "")
                            + self._transcript_interim.get(tid, "")
                        ).strip()
                        if combined:
                            await self.emit(
                                {
                                    "type": "transcript",
                                    "role": role,
                                    "id": tid,
                                    "text": combined,
                                    "delta": False,
                                    "final": False,
                                }
                            )

                    elif ev_type == "output.transcript.stop":
                        self._transcript_roles.pop(tid, None)
                        acc = self._transcript_final.pop(tid, "")
                        interim = self._transcript_interim.pop(tid, "")
                        final_text = (acc or interim or text).strip()
                        if text and acc and not acc.endswith(text):
                            if len(text) > len(acc) and text.startswith(acc.strip()):
                                final_text = text.strip()
                            else:
                                final_text = (acc + text).strip()
                        if final_text:
                            await self.emit(
                                {
                                    "type": "transcript",
                                    "role": role,
                                    "id": tid,
                                    "text": final_text,
                                    "delta": False,
                                    "final": True,
                                }
                            )

                elif ev_type == "output.interrupted":
                    await self.emit({"type": "interrupted"})
                    await self.emit({"type": "status", "state": "listening"})

                elif ev_type == "interaction.status_update":
                    status = ev.get("status") or getattr(raw_event, "status", "")
                    if status == "idle":
                        await self.emit({"type": "turn_done"})
                        await self.emit({"type": "status", "state": "listening"})
                    elif status == "in_progress":
                        await self.emit({"type": "status", "state": "thinking"})

                elif ev_type == "interaction.requires_reconnection":
                    await self.emit(
                        {
                            "type": "error",
                            "message": "Gemini Live 会话需要重连，请点击重新开始会话。",
                        }
                    )

                elif ev_type == "error":
                    err_obj = ev.get("error") or getattr(raw_event, "error", {})
                    err_dict = _to_dict(err_obj)
                    msg = err_dict.get("message") or str(err_obj)
                    await self.emit({"type": "error", "message": f"Gemini Live 错误：{msg}"})

        except asyncio.CancelledError:
            pass
        except Exception as exc:
            if not self.closed:
                await self.emit({"type": "error", "message": f"Gemini Live 连接已断开：{exc}"})
