from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


class ConfigError(Exception):
    """Raised when required configuration is missing or invalid."""


@dataclass(frozen=True)
class Settings:
    token: str
    company_id: str | None = None
    user_id: str | None = None
    base_url: str = "https://platform.quip.com"

    @classmethod
    def load(cls, env_file: Path | None = None) -> Settings:
        if env_file is not None:
            load_dotenv(env_file)
        else:
            load_dotenv()

        token = os.getenv("QUIP_TOKEN", "").strip()
        company_id = os.getenv("QUIP_COMPANY_ID", "").strip() or None
        user_id = os.getenv("QUIP_USER_ID", "").strip() or None
        base_url = os.getenv("QUIP_BASE_URL", "https://platform.quip.com").strip().rstrip("/")

        if not token:
            raise ConfigError(
                "Missing required environment variable: QUIP_TOKEN. "
                "Copy .env.example to .env and add your personal access token."
            )

        return cls(token=token, company_id=company_id, user_id=user_id, base_url=base_url)
