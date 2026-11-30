"""Local-trial helpers: the demo-seed pipeline walk and the generated .env defaults."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import demoseed
from app.cli import main as cli_main
from app.core.config import get_settings
from app.devsetup import LOCAL_TRIAL_SETTINGS, add_missing_trial_settings, render_env
from app.models import Content, PublishingJob


@pytest.fixture
def trial_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    s = get_settings()
    monkeypatch.setattr(s, "ai_provider", "demo")
    monkeypatch.setattr(s, "tts_provider", "demo")
    monkeypatch.setattr(s, "publishing_mode", "sandbox")


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("ai_provider", "openai", "AI_PROVIDER=demo"),
        ("publishing_mode", "live", "PUBLISHING_MODE=sandbox"),
        ("environment", "production", "local trials only"),
    ],
)
def test_refuses_outside_offline_trial(
    trial_mode: None, monkeypatch: pytest.MonkeyPatch, field: str, value: str, message: str
) -> None:
    monkeypatch.setattr(get_settings(), field, value)
    with pytest.raises(demoseed.DemoSeedError, match=message):
        demoseed.seed(log=lambda _m: None)


def test_needs_an_admin(trial_mode: None) -> None:
    with pytest.raises(demoseed.DemoSeedError, match="administrator"):
        demoseed.seed(log=lambda _m: None)


def test_walks_the_whole_pipeline_once(trial_mode: None, admin, db: Session) -> None:  # noqa: ANN001
    summary = demoseed.seed(log=lambda _m: None)
    assert summary["skipped"] is False
    assert summary["status"] == "published"
    content = db.get(Content, summary["content_id"])
    assert content is not None and content.is_demo
    jobs = db.scalars(select(PublishingJob).where(PublishingJob.content_id == content.id)).all()
    assert jobs and all(j.privacy_status.value == "private" for j in jobs)

    # Running it again changes nothing.
    assert demoseed.seed(log=lambda _m: None) == {"skipped": True}
    assert db.scalar(select(func.count()).select_from(Content)) == 1


def test_cli_reports_errors(trial_mode: None, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli_main(["demo-seed"]) == 1
    assert "administrator" in capsys.readouterr().err


def test_generated_env_uses_offline_trial_settings() -> None:
    env = render_env("sqlite:///./ccipa-dev.db")
    assert "AI_PROVIDER=demo" in env.splitlines()
    assert "PUBLISHING_MODE=sandbox" in env.splitlines()
    assert "ALLOW_PUBLIC_PUBLISHING=false" in env.splitlines()


def test_add_missing_trial_settings_keeps_existing_values(tmp_path: Path) -> None:
    old = tmp_path / ".env"
    old.write_text("DATABASE_URL=sqlite:///./x.db\nAI_PROVIDER=openai\n", encoding="utf-8")
    assert add_missing_trial_settings(old) == ["PUBLISHING_MODE"]
    lines = old.read_text(encoding="utf-8").splitlines()
    assert "AI_PROVIDER=openai" in lines and "AI_PROVIDER=demo" not in lines
    assert "PUBLISHING_MODE=sandbox" in lines
    assert add_missing_trial_settings(old) == []  # idempotent
    assert all(line in lines for line in LOCAL_TRIAL_SETTINGS if line.startswith("#"))
