"""설정 파일과 환경변수(비밀값)를 읽습니다."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
OUTPUT = ROOT / "output"


def _load(path: Path) -> dict:
    if not path.exists():
        return {}
    with open(path, encoding="utf-8") as fp:
        return yaml.safe_load(fp) or {}


@dataclass
class Secrets:
    anthropic_key: str = ""
    telegram_token: str = ""
    telegram_chat_id: str = ""
    ig_user_id: str = ""
    ig_token: str = ""
    github_repo: str = ""      # "아이디/저장소" — Actions에서 자동으로 채워짐
    github_branch: str = "main"

    @classmethod
    def from_env(cls) -> "Secrets":
        return cls(
            anthropic_key=os.getenv("ANTHROPIC_API_KEY", ""),
            telegram_token=os.getenv("TELEGRAM_BOT_TOKEN", ""),
            telegram_chat_id=os.getenv("TELEGRAM_CHAT_ID", ""),
            ig_user_id=os.getenv("IG_USER_ID", ""),
            ig_token=os.getenv("IG_ACCESS_TOKEN", ""),
            github_repo=os.getenv("GITHUB_REPOSITORY", ""),
            github_branch=os.getenv("GITHUB_REF_NAME", "main") or "main",
        )


@dataclass
class Config:
    settings: dict = field(default_factory=dict)
    brands: dict = field(default_factory=dict)
    ftc: dict = field(default_factory=dict)
    secrets: Secrets = field(default_factory=Secrets)

    def get(self, dotted: str, default=None):
        cur = self.settings
        for part in dotted.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur

    def image_base_url(self) -> str:
        base = self.get("instagram.image_base_url") or ""
        if base:
            return base.rstrip("/")
        s = self.secrets
        if s.github_repo:
            return f"https://raw.githubusercontent.com/{s.github_repo}/{s.github_branch}"
        return ""


def load() -> Config:
    return Config(
        settings=_load(ROOT / "config" / "settings.yaml"),
        brands=_load(ROOT / "config" / "brands.yaml"),
        ftc=_load(DATA / "brands_ftc.yaml"),
        secrets=Secrets.from_env(),
    )
