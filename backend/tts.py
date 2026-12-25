"""English TTS synthesis using Microsoft edge-tts (supports normal & slow shadowing speeds)."""

from __future__ import annotations

import base64
import io

import edge_tts

from .config import get_env


async def synthesize_english_mp3(
    text: str,
    speed: float = 1.0,
    voice: str | None = None,
) -> bytes:
    """Synthesize English speech to MP3 bytes.

    Args:
        text: English text to speak.
        speed: Playback rate multiplier (e.g. 0.75 for slow shadowing, 1.0 for normal).
        voice: Optional edge-tts voice name.
    """
    cleaned = text.strip()
    if not cleaned:
        return b""

    chosen_voice = voice or get_env("TTS_VOICE", "en-US-JennyNeural")
    pct = int(round((max(0.5, min(1.5, speed)) - 1.0) * 100))
    rate_str = f"{pct:+d}%"

    communicate = edge_tts.Communicate(cleaned, voice=chosen_voice, rate=rate_str)
    buf = io.BytesIO()
    async for chunk in communicate.stream():
        if chunk.get("type") == "audio" and chunk.get("data"):
            buf.write(chunk["data"])
    return buf.getvalue()


async def synthesize_english_b64(
    text: str,
    speed: float = 1.0,
    voice: str | None = None,
) -> str:
    audio_bytes = await synthesize_english_mp3(text=text, speed=speed, voice=voice)
    return base64.b64encode(audio_bytes).decode("ascii")
