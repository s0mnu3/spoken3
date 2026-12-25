"""FastAPI server for Spoken - Mobile-First English Speaking Practice PWA."""

from __future__ import annotations

import asyncio
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .coach import polish_expression
from .config import (
    ROOT_DIR,
    SCENARIO_MAP,
    SCENARIOS,
    build_roleplay_system_prompt,
    get_engine_availability,
)
from .engines import (
    BaseVoiceEngine,
    DeepSeekVoiceEngine,
    EngineConfig,
    GeminiLiveEngine,
    QwenRealtimeEngine,
)
from .tts import synthesize_english_mp3

FRONTEND_DIR = ROOT_DIR / "frontend"

app = FastAPI(title="Spoken — English Speaking Practice", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class PolishRequest(BaseModel):
    user_sentence: str = Field(..., min_length=1, max_length=2000)
    context: List[Dict[str, str]] = Field(default_factory=list)
    scenario_title: str = ""
    provider: Optional[str] = None


class TTSRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=2000)
    speed: float = Field(default=1.0, ge=0.5, le=1.5)
    voice: Optional[str] = None


@app.get("/api/config")
async def api_config() -> Dict[str, Any]:
    return {
        "engines": get_engine_availability(),
        "scenarios": [asdict(s) for s in SCENARIOS],
        "difficulties": [
            {"id": "beginner", "label": "初级 · 简洁清晰"},
            {"id": "intermediate", "label": "中级 · 自然日常"},
            {"id": "advanced", "label": "进阶 · 地道母语"},
        ],
    }


@app.post("/api/polish")
async def api_polish(req: PolishRequest) -> Dict[str, Any]:
    try:
        return await polish_expression(
            user_sentence=req.user_sentence,
            context=req.context,
            scenario_title=req.scenario_title,
            provider=req.provider,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/api/tts")
async def api_tts(req: TTSRequest) -> Response:
    try:
        audio_bytes = await synthesize_english_mp3(
            text=req.text,
            speed=req.speed,
            voice=req.voice,
        )
        if not audio_bytes:
            raise HTTPException(status_code=400, detail="无法合成空文本。")
        return Response(content=audio_bytes, media_type="audio/mpeg")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"语音合成失败：{exc}") from exc


def _create_engine(engine_name: str, config: EngineConfig, emit) -> BaseVoiceEngine:
    if engine_name == "gemini":
        return GeminiLiveEngine(config, emit)
    if engine_name == "qwen":
        return QwenRealtimeEngine(config, emit)
    if engine_name == "deepseek":
        return DeepSeekVoiceEngine(config, emit)
    raise ValueError(f"不支持的引擎类型：{engine_name}")


@app.websocket("/ws/session")
async def ws_session(websocket: WebSocket) -> None:
    await websocket.accept()
    send_lock = asyncio.Lock()
    engine: Optional[BaseVoiceEngine] = None
    mic_paused = False

    async def emit(payload: Dict[str, Any]) -> None:
        async with send_lock:
            try:
                await websocket.send_json(payload)
            except Exception:
                pass

    try:
        while True:
            msg = await websocket.receive_json()
            msg_type = msg.get("type")

            if msg_type == "start":
                if engine is not None:
                    await engine.close()
                    engine = None
                mic_paused = False

                engine_name = (msg.get("engine") or "deepseek").lower()
                scenario_id = msg.get("scenario_id") or "casual_chat"
                custom_scenario = msg.get("custom_scenario") or ""
                difficulty = msg.get("difficulty") or "intermediate"
                continuous = bool(msg.get("continuous", True))

                preset = SCENARIO_MAP.get(scenario_id, SCENARIO_MAP["casual_chat"])
                sys_prompt = build_roleplay_system_prompt(
                    scenario_id=scenario_id,
                    custom_scenario=custom_scenario,
                    difficulty=difficulty,
                )
                cfg = EngineConfig(
                    scenario_id=scenario_id,
                    scenario_title=preset.title,
                    custom_scenario=custom_scenario,
                    difficulty=difficulty,
                    system_prompt=sys_prompt,
                    starter=preset.starter,
                    continuous=continuous,
                )

                await emit({"type": "status", "state": "connecting"})
                try:
                    engine = _create_engine(engine_name, cfg, emit)
                    await engine.start()
                except Exception as exc:
                    if engine is not None:
                        await engine.close()
                        engine = None
                    await emit({"type": "error", "message": str(exc)})

            elif msg_type == "audio_chunk":
                if engine is not None and not mic_paused:
                    await engine.send_audio_pcm(msg.get("data") or "")

            elif msg_type == "user_text":
                if engine is not None:
                    await engine.send_user_text(msg.get("text") or "")

            elif msg_type == "repeat_shadow":
                if engine is not None:
                    await engine.request_repeat_shadow(
                        sentence=msg.get("text") or "",
                        slow=bool(msg.get("slow", True)),
                        with_feedback=bool(msg.get("with_feedback", True)),
                    )

            elif msg_type == "pause_mic":
                mic_paused = bool(msg.get("paused", False))
                await emit(
                    {
                        "type": "status",
                        "state": "paused" if mic_paused else "listening",
                    }
                )

            elif msg_type == "interrupt":
                if engine is not None:
                    await engine.interrupt()

            elif msg_type == "stop":
                if engine is not None:
                    await engine.close()
                    engine = None
                await emit({"type": "status", "state": "idle"})

    except WebSocketDisconnect:
        pass
    except Exception as exc:
        await emit({"type": "error", "message": f"会话异常：{exc}"})
    finally:
        if engine is not None:
            await engine.close()


# Serve PWA files cleanly from root + static assets
@app.get("/")
async def serve_index() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "index.html")


@app.get("/manifest.json")
async def serve_manifest() -> FileResponse:
    return FileResponse(
        FRONTEND_DIR / "manifest.json",
        media_type="application/manifest+json",
    )


@app.get("/sw.js")
async def serve_sw() -> FileResponse:
    return FileResponse(
        FRONTEND_DIR / "sw.js",
        media_type="application/javascript",
    )


@app.get("/icon.svg")
async def serve_icon() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "icon.svg", media_type="image/svg+xml")


if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")
