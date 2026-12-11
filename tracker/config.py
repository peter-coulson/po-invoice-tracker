"""Loads settings and templates from config/."""

import tomllib
from pathlib import Path

from pydantic import BaseModel

ROOT = Path(__file__).resolve().parent.parent / "config"


class Settings(BaseModel):
    chaser_days: list[int]
    chaser_owner_days: int
    renewal_days: list[int]
    confirm_days: int
    confidence_threshold: float
    openai_model: str
    reasoning_effort: str
    slack_channel: str
    finance_address: str
    timezone: str
    currency_symbol: str
    portal_names: dict[str, str]


class Config(BaseModel):
    settings: Settings
    templates: dict[str, str]  # file stem -> text
    parser_prompt: str


def load_config(root: Path = ROOT) -> Config:
    raw = tomllib.loads((root / "settings.toml").read_text())
    settings = Settings(
        chaser_days=raw["days"]["chasers"],
        chaser_owner_days=raw["days"]["chasers_to_owner"],
        renewal_days=raw["days"]["renewals"],
        confirm_days=raw["days"]["confirmation"],
        confidence_threshold=raw["parser"]["confidence_threshold"],
        openai_model=raw["parser"]["model"],
        reasoning_effort=raw["parser"]["reasoning_effort"],
        slack_channel=raw["slack"]["channel"],
        finance_address=raw["email"]["finance_address"],
        timezone=raw["locale"]["timezone"],
        currency_symbol=raw["locale"]["currency_symbol"],
        portal_names=raw["portals"],
    )
    templates = {p.stem: p.read_text().strip() for p in sorted((root / "templates").glob("*.txt"))}
    return Config(settings=settings, templates=templates, parser_prompt=(root / "prompts" / "parser.txt").read_text())
