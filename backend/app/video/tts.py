"""Text-to-speech for narration.

* OpenAITTS: the OpenAI speech endpoint (voice, style instructions, speed). NOT yet verified
  against the live API.
* DemoTTS: offline placeholder (a soft tone whose length matches natural speaking pace), so
  rendering can be tried locally. Demo narration is marked and never publishable.
"""

from __future__ import annotations

from typing import Protocol

from app.core.config import get_settings
from app.video import ffmpeg

DEMO_WORDS_PER_SECOND = 2.5


class TTSError(Exception):
    pass


class TTSProvider(Protocol):
    name: str
    is_demo: bool

    def synthesize(self, text: str, out_path: str, *, voice: str, style: str, speed: float) -> None:
        """Write narration for `text` as an audio file (MP3 or WAV) at out_path."""


def resolve_voice(voice: str | None) -> str:
    s = get_settings()
    choice = (voice or s.default_narration_voice).lower()
    if choice == "male":
        return s.tts_voice_male
    if choice == "female":
        return s.tts_voice_female
    return choice  # an explicit provider voice name


class OpenAITTS:
    name = "openai"
    is_demo = False

    def __init__(self) -> None:
        from openai import OpenAI

        s = get_settings()
        if not s.openai_api_key:
            raise TTSError("OPENAI_API_KEY must be set for OpenAI TTS")
        self.model = s.openai_tts_model
        self.client = OpenAI(
            api_key=s.openai_api_key,
            base_url=s.openai_base_url,
            timeout=s.openai_timeout_seconds,
            max_retries=2,
        )

    def synthesize(self, text: str, out_path: str, *, voice: str, style: str, speed: float) -> None:
        kwargs: dict[str, object] = {
            "model": self.model,
            "voice": voice,
            "input": text,
            "response_format": "mp3",
            "speed": speed,
        }
        if style and "tts-1" not in self.model:
            kwargs["instructions"] = f"Speak as a {style}."
        try:
            with self.client.audio.speech.with_streaming_response.create(**kwargs) as resp:
                resp.stream_to_file(out_path)
        except Exception as exc:
            raise TTSError(f"TTS request failed: {type(exc).__name__}: {exc}") from exc


class DemoTTS:
    name = "demo"
    is_demo = True

    def synthesize(self, text: str, out_path: str, *, voice: str, style: str, speed: float) -> None:
        words = max(1, len(text.split()))
        seconds = max(1.0, words / (DEMO_WORDS_PER_SECOND * speed))
        freq = 220 if voice == get_settings().tts_voice_male else 330
        ffmpeg.run(
            [
                "-f",
                "lavfi",
                "-i",
                f"sine=frequency={freq}:duration={seconds:.2f}",
                "-af",
                "volume=0.05",
                "-ar",
                "24000",
                "-ac",
                "1",
                out_path,
            ]
        )


_override: TTSProvider | None = None


def set_tts(provider: TTSProvider | None) -> None:
    global _override
    _override = provider


def get_tts() -> TTSProvider | None:
    if _override is not None:
        return _override
    s = get_settings()
    mode = s.tts_provider or s.ai_provider
    if mode == "openai":
        return OpenAITTS()
    if mode == "demo":
        return DemoTTS()
    return None
