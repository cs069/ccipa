"""Fakes for content production tests: no network, no AI calls."""

from __future__ import annotations

import os
import subprocess

import httpx

from app.ai.content import (
    ClaimVerdict,
    ContentAIError,
    Fact,
    Scene,
    ScriptBrief,
    ScriptDraft,
    Understanding,
)
from app.models.enums import FactCheckVerdict, SourceVideoStatus, VideoFormat
from app.video.ffmpeg import ffmpeg_exe
from tests.discovery_helpers import add_licence, fetcher_for, make_creator_source
from tests.pipeline_helpers import make_video

TRANSLATION = (
    "The sky looks blue because sunlight is scattered by the molecules of the air and blue "
    "light is scattered much more strongly than red light which is why we see blue overhead"
)


class FakeContentAI:
    name = "fake"
    is_demo = False
    model = "fake-model"

    def __init__(self) -> None:
        self.verdicts: dict[str, FactCheckVerdict] = {}
        self.briefs: list[ScriptBrief] = []
        self.transcribed: list[str] = []
        self.copy_source = 0  # number of script calls that should copy the source
        self.refs = [
            {
                "title": "NASA",
                "url": "https://science.nasa.gov/sky",
                "publisher": "NASA",
                "kind": "institution",
            }
        ]
        self.fail_understand = False
        self.claims_override: list[str] | None = None

    def transcribe(self, audio_path: str, language: str) -> str:
        self.transcribed.append(audio_path)
        return "天空是蓝色的因为瑞利散射"

    def understand(self, title, description, transcript, language) -> Understanding:
        if self.fail_understand:
            raise ContentAIError("temporary outage")
        return Understanding(
            translation_en=TRANSLATION,
            topic="Why the sky is blue",
            key_facts=[
                Fact("Air molecules scatter sunlight.", "high"),
                Fact("Blue light scatters more than red light.", "high"),
            ],
            questionable=["The sky is blue because it reflects the ocean."],
        )

    def write_script(self, brief: ScriptBrief) -> ScriptDraft:
        self.briefs.append(brief)
        if self.copy_source > 0:
            self.copy_source -= 1
            text = TRANSLATION
        else:
            text = (
                "Look up on a clear day and you will notice a deep blue dome. "
                "Tiny particles in the atmosphere bounce shorter wavelengths around far "
                "more than longer ones, so violet and blue end up everywhere."
            )
        n = 2 if brief.format == VideoFormat.SHORT else 4
        scenes = [
            Scene(text if i == 0 else f"Part {i} of the original explanation.", f"diagram {i}")
            for i in range(n)
        ]
        return ScriptDraft(
            title=f"Why is the sky blue? ({brief.format.value})",
            hook=text,
            body="Body.",
            conclusion="So that is why.",
            scenes=scenes,
            description=f"Explainer. {brief.attribution}",
            tags=["science"],
        )

    def extract_claims(self, script_text: str) -> list[str]:
        if self.claims_override is not None:
            return self.claims_override
        return ["Air molecules scatter sunlight.", "Blue light scatters more than red light."]

    def fact_check(self, claims, topic) -> list[ClaimVerdict]:
        return [
            ClaimVerdict(
                c,
                self.verdicts.get(c, FactCheckVerdict.SUPPORTED),
                0.9,
                "Checked.",
                [dict(r) for r in self.refs],
            )
            for c in claims
        ]


def ok_fetcher(status: int = 200):
    return fetcher_for(lambda req: httpx.Response(status))


def selected_video(db, **licence):
    creator, source = make_creator_source(db)
    add_licence(db, creator, **licence)
    return make_video(db, source, status=SourceVideoStatus.SELECTED)


def make_media_file(path: str, seconds: int = 2) -> str:
    """A tiny real MP4 (test pattern + tone) generated with the bundled FFmpeg."""
    subprocess.run(  # noqa: S603
        [
            ffmpeg_exe(),
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"testsrc=size=160x120:rate=10:duration={seconds}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={seconds}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            path,
        ],
        check=True,
        capture_output=True,
    )
    assert os.path.getsize(path) > 0
    return path
