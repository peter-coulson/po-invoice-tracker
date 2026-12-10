"""Loads settings and templates from config/."""

from pathlib import Path

from pydantic import BaseModel

ROOT = Path(__file__).resolve().parent.parent / "config"


class Settings(BaseModel):
    chaser_days: list[int]
    renewal_days: list[int]
    confirm_days: int
    confidence_threshold: float
    openai_model: str
    slack_channel: str
    finance_address: str
    timezone: str
    currency_symbol: str


class Config(BaseModel):
    settings: Settings
    templates: dict[str, str]


def load_config(root: Path = ROOT) -> Config:
    raise NotImplementedError
