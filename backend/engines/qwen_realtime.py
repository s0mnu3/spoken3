"""Alibaba DashScope Qwen-Omni Realtime native audio engine."""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any, Dict, Optional

import websockets

from ..config import get_env
from .base import BaseVoiceEngine, EngineConfig, EmitFn


class QwenRealtimeEngine(BaseVoiceEngine):
    name = "qwen"
    native_audio = True

    def __init__(self, config: EngineConfig, emit: EmitFn) -> None:
        super().__init__(config, emit)
        self.api_key = get_env("DASHSCOPE_API_KEY")
        self.model = get_env("QWEN_REALTIME_MODEL", "qwen-omni-turbo-realtime")
        self.base_ws_url = get_env(
            "QWEN_REALTIME_URL",
            "wss://dashscope.aliyuncs.com/api-ws/v1/realtime",
        )
        self.voice = get_env("QWEN_VOICE", "Cherry")
        self._ws: Any = None
        self._recv_task: Optional[asyncio.Task] = None
        self._current_ai_id: Optional[str] = None
        self._current_ai_text: str = ""

    async def start(self) -> None:
        if not self.api_key:
            raise RuntimeError("未配置 DASHSCOPE_API_KEY，请先在 .env 中填写阿里云百炼 API Key。")

        sep = "&" if "?" in self.base_ws_url else "?"
        ws_url = f"{self.base_ws_url}{sep}model={self.model}"
        headers = {"Authorization": f"Bearer {self.api_key}"}

        try:
            self._ws = await websockets.connect(
                ws_url,
                additional_headers=headers,
                max_size=16 * 1024 * 1024,
                ping_interval=20,
                ping_timeout=20,
            )
        except Exception as exc:
            raise RuntimeError(
                f"连接通义千问 Realtime 失败（模型: {self.model}）：{exc}"
            ) from exc

        # Configure English spoken roleplay session with server-side VAD
        session_update = {
            "event_id": f"evt_{uuid.uuid4().hex[:10]}",
            "type": "session.update",
            "session": {
                "modalities": ["text", "audio"],
                "instructions": self.config.system_prompt,
                "voice": self.voice,
                "input_audio_format": "pcm16",
                "output_audio_format": "pcm16",
                "turn_detection": {
                    "type": "server_vad",
                    "threshold": 0.5,
                    "silence_duration_ms": 750,
                },
            },
        }
        await self._ws.send(json.dumps(session_update))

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

        # Ask Qwen to deliver the opening greeting immediately in character
        await self._send_text_turn(
            "Start our English roleplay right now with a short, natural opening greeting in character (1-2 sentences)."
        )

    async def send_audio_pcm(self, b64_pcm_16k: str) -> None:
        if self.closed or not self._ws or not b64_pcm_16k:
            return
        try:
            await self._ws.send(
                json.dumps(
                    {
                        "event_id": f"evt_{uuid.uuid4().hex[:8]}",
                        "type": "input_audio_buffer.append",
                        "audio": b64_pcm_16k,
                    }
                )
            )
        except Exception:
            pass

    async def send_user_text(self, text: str) -> None:
        cleaned = text.strip()
        if not cleaned or self.closed or not self._ws:
            return
        await self._send_text_turn(cleaned)

    async def request_repeat_shadow(
        self,
        sentence: str,
        slow: bool = True,
        with_feedback: bool = True,
    ) -> None:
        cleaned = sentence.strip()
        if not cleaned or self.closed or not self._ws:
            return
        await self.interrupt()
        pace = "slowly and clearly" if slow else "naturally and clearly"
        if with_feedback:
            prompt = (
                f"Shadowing practice: Please repeat this exact English sentence {pace}: "
                f"\"{cleaned}\" Then pause and wait for me to repeat it after you, "
                "listen to my pronunciation, and give me brief, encouraging feedback."
            )
        else:
            prompt = f"Please repeat this exact English sentence {pace}: \"{cleaned}\""
        await self._send_text_turn(prompt)

    async def interrupt(self) -> None:
        if self.closed or not self._ws:
            return
        try:
            await self._ws.send(
                json.dumps(
                    {
                        "event_id": f"evt_{uuid.uuid4().hex[:8]}",
                        "type": "response.cancel",
                    }
                )
            )
        except Exception:
            pass
        await self.emit({"type": "interrupted"})

    async def close(self) -> None:
        self.closed = True
        if self._recv_task and not self._recv_task.done():
            self._recv_task.cancel()
            try:
                await self._recv_task
            except asyncio.CancelledError:
                pass
        if self._ws:
            try:
                await self._ws.close()
            except Exception:
                pass
            self._ws = None

    async def _send_text_turn(self, text: str) -> None:
        if not self._ws or self.closed:
            return
        await self._ws.send(
            json.dumps(
                {
                    "event_id": f"evt_{uuid.uuid4().hex[:8]}",
                    "type": "conversation.item.create",
                    "item": {
                        "type": "message",
                        "role": "user",
                        "content": [{"type": "input_text", "text": text}],
                    },
                }
            )
        )
        await self._ws.send(
            json.dumps(
                {
                    "event_id": f"evt_{uuid.uuid4().hex[:8]}",
                    "type": "response.create",
                }
            )
        )

    async def _receive_loop(self) -> None:
        try:
            async for raw in self._ws:
                if self.closed:
                    break
                if isinstance(raw, bytes):
                    continue
                try:
                    event: Dict[str, Any] = json.loads(raw)
                except json.JSONDecodeError:
                    continue

                ev_type = event.get("type", "")

                if ev_type == "input_audio_buffer.speech_started":
                    await self.emit({"type": "interrupted"})
                    await self.emit({"type": "status", "state": "listening"})

                elif ev_type == "input_audio_buffer.speech_stopped":
                    await self.emit({"type": "status", "state": "thinking"})

                elif ev_type == "conversation.item.input_audio_transcription.completed":
                    transcript = (event.get("transcript") or "").strip()
                    if transcript:
                        item_id = event.get("item_id") or f"qw-u-{uuid.uuid4().hex[:8]}"
                        await self.emit(
                            {
                                "type": "transcript",
                                "role": "user",
                                "id": item_id,
                                "text": transcript,
                                "delta": False,
                                "final": True,
                            }
                        )

                elif ev_type == "response.created":
                    self._current_ai_id = (
                        event.get("response", {}).get("id")
                        or f"qw-a-{uuid.uuid4().hex[:8]}"
                    )
                    self._current_ai_text = ""

                elif ev_type in ("response.audio_transcript.delta", "response.text.delta"):
                    delta = event.get("delta") or ""
                    if delta:
                        if not self._current_ai_id:
                            self._current_ai_id = f"qw-a-{uuid.uuid4().hex[:8]}"
                        self._current_ai_text += delta
                        await self.emit(
                            {
                                "type": "transcript",
                                "role": "assistant",
                                "id": self._current_ai_id,
                                "text": delta,
                                "delta": True,
                                "final": False,
                            }
                        )

                elif ev_type in ("response.audio_transcript.done", "response.text.done"):
                    final_text = (
                        event.get("transcript")
                        or event.get("text")
                        or self._current_ai_text
                    ).strip()
                    if final_text and self._current_ai_id:
                        await self.emit(
                            {
                                "type": "transcript",
                                "role": "assistant",
                                "id": self._current_ai_id,
                                "text": final_text,
                                "delta": False,
                                "final": True,
                            }
                        )

                elif ev_type == "response.audio.delta":
                    b64_audio = event.get("delta") or ""
                    if b64_audio:
                        await self.emit({"type": "status", "state": "speaking"})
                        await self.emit(
                            {
                                "type": "audio_pcm",
                                "data": b64_audio,
                                "sample_rate": 24000,
                            }
                        )

                elif ev_type == "response.done":
                    self._current_ai_id = None
                    self._current_ai_text = ""
                    await self.emit({"type": "turn_done"})
                    await self.emit({"type": "status", "state": "listening"})

                elif ev_type == "error":
                    err_obj = event.get("error") or {}
                    msg = err_obj.get("message") or json.dumps(err_obj, ensure_ascii=False)
                    await self.emit({"type": "error", "message": f"通义千问 Realtime 错误：{msg}"})

        except asyncio.CancelledError:
            pass
        except Exception as exc:
            if not self.closed:
                await self.emit({"type": "error", "message": f"通义千问连接已断开：{exc}"})
