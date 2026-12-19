"""Runtime configuration, loaded from environment variables / a local .env file."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
RUNTIME_DIR = DATA_DIR / "runtime"

load_dotenv(ROOT_DIR / ".env")


def _env(name: str, default: str | None = None) -> str | None:
    value = os.getenv(name)
    return value.strip() if value and value.strip() else default


@dataclass(frozen=True)
class Settings:
    hindsight_base_url: str
    hindsight_api_key: str | None
    bank_id: str
    llm_base_url: str
    llm_api_key: str | None
    llm_model: str
    company: str

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            hindsight_base_url=_env("HINDSIGHT_BASE_URL", "https://api.hindsight.ai"),
            hindsight_api_key=_env("HINDSIGHT_API_KEY"),
            bank_id=_env("HINDSIGHT_BANK_ID", "dejavu-oncall"),
            llm_base_url=_env("LLM_BASE_URL", "https://api.groq.com/openai/v1"),
            llm_api_key=_env("GROQ_API_KEY") or _env("LLM_API_KEY"),
            llm_model=_env("LLM_MODEL", "openai/gpt-oss-120b"),
            company=_env("COMPANY_NAME", "Kestrel Pay"),
        )


settings = Settings.from_env()
