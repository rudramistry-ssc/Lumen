"""Private model settings, loaded from the workspace .env or environment."""
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict
from signspeak_ocr import VlmConfig

ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ROOT / ".env", env_prefix="SIGNSPEAK_VLM_", extra="ignore"
    )
    base_url: str = "http://127.0.0.1:18000/v1"
    model: str = "hackathon-llm"
    api_key: str | None = None
    timeout_seconds: float = 180.0

    def vlm_config(self) -> VlmConfig:
        return VlmConfig(base_url=self.base_url, model=self.model,
                         api_key=self.api_key, timeout_seconds=self.timeout_seconds)


@lru_cache
def get_settings() -> Settings:
    return Settings()
