"""DeepSeek continuous English speaking engine (streaming LLM + sentence edge-tts)."""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from typing import Dict, List, Optional

import httpx

from ..config import get_env
from ..tts import synthesize_english_b64
from .base import BaseVoiceEngine, EngineConfig, EmitFn

SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+")


class DeepSeekVoiceEngine(BaseVoiceEngine):
    name = "deepseek"
    native_audio = False

    def __init__(self, config: EngineConfig, emit: EmitFn) -> None:
        super().__init__(config, emit)
        self.api_key = get_env("DEEPSEEK_API_KEY")
        self.base_url = get_env("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1")
        self.model = get_env("DEEPSEEK_MODEL", "deepseek-chat")
        self.messages: List[Dict[str, str]] = [
            {"role": "system", "content": config.system_prompt}
        ]
        self._active_task: Optional[asyncio.Task] = None
        self._shadow_target: Optional[str] = None

    async def start(self) -> None:
        if not self.api_key:
            raise RuntimeError("未配置 DEEPSEEK_API_KEY，请先在 .env 中填写。")

        await self.emit(
            {
                "type": "ready",
                "engine": self.name,
                "model": self.model,
                "native_audio": False,
            }
        )

        # Speak opening roleplay line immediately for zero-click immersion
        starter = self.config.starter
        if self.config.scenario_id == "free_topic" and self.config.custom_scenario.strip():
            await self._run_turn(
                user_prompt=(
                    "Start the roleplay immediately with a brief, natural opening greeting "
                    "in character (1-2 sentences)."
                ),
                record_user=False,
            )
        else:
            self.messages.append({"role": "assistant", "content": starter})
            turn_id = f"ds-{uuid.uuid4().hex[:8]}"
            await self.emit({"type": "status", "state": "speaking"})
            await self.emit(
                {
                    "type": "transcript",
                    "role": "assistant",
                    "id": turn_id,
                    "text": starter,
                    "delta": False,
                    "final": True,
                }
            )
            b64 = await synthesize_english_b64(starter, speed=1.0)
            if b64 and not self.closed:
                await self.emit({"type": "audio_mp3", "data": b64})
            await self.emit({"type": "turn_done"})
            await self.emit({"type": "status", "state": "listening"})

    async def send_audio_pcm(self, b64_pcm_16k: str) -> None:
        # DeepSeek mode uses browser SpeechRecognition / text utterances rather than raw PCM
        return

    async def send_user_text(self, text: str) -> None:
        cleaned = text.strip()
        if not cleaned or self.closed:
            return
        await self.interrupt()
        self._active_task = asyncio.create_task(self._run_turn(cleaned, record_user=True))

    async def request_repeat_shadow(
        self,
        sentence: str,
        slow: bool = True,
        with_feedback: bool = True,
    ) -> None:
        cleaned = sentence.strip()
        if not cleaned or self.closed:
            return
        await self.interrupt()
        speed = 0.78 if slow else 1.0
        if with_feedback:
            self._shadow_target = cleaned

        await self.emit({"type": "status", "state": "speaking"})
        b64 = await synthesize_english_b64(cleaned, speed=speed)
        if b64 and not self.closed:
            await self.emit({"type": "audio_mp3", "data": b64})
        await self.emit({"type": "turn_done"})
        await self.emit({"type": "status", "state": "listening"})

    async def interrupt(self) -> None:
        if self._active_task and not self._active_task.done():
            self._active_task.cancel()
            try:
                await self._active_task
            except asyncio.CancelledError:
                pass
        self._active_task = None
        await self.emit({"type": "interrupted"})

    async def close(self) -> None:
        self.closed = True
        if self._active_task and not self._active_task.done():
            self._active_task.cancel()
            try:
                await self._active_task
            except asyncio.CancelledError:
                pass

    async def _run_turn(self, user_prompt: str, record_user: bool = True) -> None:
        try:
            await self.emit({"type": "status", "state": "thinking"})

            turn_messages = list(self.messages)
            if self._shadow_target and record_user:
                target = self._shadow_target
                self._shadow_target = None
                shadow_instruction = (
                    f"[Shadowing practice] The user just repeated the target sentence: \"{target}\". "
                    f"Their recognized speech was: \"{user_prompt}\". "
                    "Briefly praise or gently correct any missed/misheard words in 1 short encouraging English sentence, "
                    "then naturally continue the roleplay."
                )
                turn_messages.append({"role": "user", "content": shadow_instruction})
                self.messages.append({"role": "user", "content": user_prompt})
            else:
                turn_messages.append({"role": "user", "content": user_prompt})
                if record_user:
                    self.messages.append({"role": "user", "content": user_prompt})

            # Keep rolling history bounded
            if len(self.messages) > 25:
                self.messages = [self.messages[0]] + self.messages[-24:]

            turn_id = f"ds-{uuid.uuid4().hex[:8]}"
            full_reply = ""
            sentence_buf = ""
            tts_queue: asyncio.Queue[Optional[str]] = asyncio.Queue()

            async def tts_worker() -> None:
                started_speaking = False
                while True:
                    seg = await tts_queue.get()
                    if seg is None:
                        break
                    seg = seg.strip()
                    if not seg:
                        continue
                    if not started_speaking:
                        started_speaking = True
                        await self.emit({"type": "status", "state": "speaking"})
                    b64 = await synthesize_english_b64(seg, speed=1.0)
                    if b64 and not self.closed:
                        await self.emit({"type": "audio_mp3", "data": b64})

            worker_task = asyncio.create_task(tts_worker())
            try:
                url = self.base_url.rstrip("/") + "/chat/completions"
                headers = {
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                }
                payload = {
                    "model": self.model,
                    "messages": turn_messages,
                    "temperature": 0.7,
                    "stream": True,
                }
                async with httpx.AsyncClient(timeout=60.0) as client:
                    async with client.stream("POST", url, headers=headers, json=payload) as resp:
                        if resp.status_code >= 400:
                            err_body = (await resp.aread()).decode("utf-8", errors="ignore")
                            raise RuntimeError(f"DeepSeek API 错误 ({resp.status_code}): {err_body[:240]}")

                        async for line in resp.aiter_lines():
                            if not line or not line.startswith("data:"):
                                continue
                            data_str = line[5:].strip()
                            if data_str == "[DONE]":
                                break
                            try:
                                chunk = json.loads(data_str)
                            except json.JSONDecodeError:
                                continue
                            delta = (
                                chunk.get("choices", [{}])[0]
                                .get("delta", {})
                                .get("content")
                            )
                            if not delta:
                                continue

                            full_reply += delta
                            sentence_buf += delta
                            await self.emit(
                                {
                                    "type": "transcript",
                                    "role": "assistant",
                                    "id": turn_id,
                                    "text": delta,
                                    "delta": True,
                                    "final": False,
                                }
                            )

                            parts = SENTENCE_SPLIT_RE.split(sentence_buf)
                            if len(parts) > 1:
                                for ready_seg in parts[:-1]:
                                    if ready_seg.strip():
                                        await tts_queue.put(ready_seg.strip())
                                sentence_buf = parts[-1]

                if sentence_buf.strip():
                    await tts_queue.put(sentence_buf.strip())
                await tts_queue.put(None)
                await worker_task
            finally:
                if not worker_task.done():
                    worker_task.cancel()
                    try:
                        await worker_task
                    except asyncio.CancelledError:
                        pass

            if full_reply.strip():
                self.messages.append({"role": "assistant", "content": full_reply.strip()})
                await self.emit(
                    {
                        "type": "transcript",
                        "role": "assistant",
                        "id": turn_id,
                        "text": full_reply.strip(),
                        "delta": False,
                        "final": True,
                    }
                )
            await self.emit({"type": "turn_done"})
            await self.emit({"type": "status", "state": "listening"})

        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await self.emit({"type": "error", "message": f"DeepSeek 对话出错：{exc}"})
            await self.emit({"type": "status", "state": "listening"})
