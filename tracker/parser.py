"""Reads a portal email into fixed fields with OpenAI. It reads; rules decide what happens."""

import os
from pathlib import Path

from openai import OpenAI

from tracker.models import EmailIn, Parsed

ENV = Path(__file__).resolve().parent.parent / ".env"


def api_key() -> str | None:
    if os.environ.get("OPENAI_API_KEY"):
        return os.environ["OPENAI_API_KEY"]
    if ENV.exists():
        for line in ENV.read_text().splitlines():
            key, _, value = line.partition("=")
            if key.strip() == "OPENAI_API_KEY":
                return value.strip().strip("'\"")
    return None


class OpenAIParser:
    def __init__(self, cfg):
        key = api_key()
        if not key:
            raise RuntimeError("OPENAI_API_KEY is not set")
        self.client = OpenAI(api_key=key, timeout=60, max_retries=2)
        self.model = cfg.settings.openai_model
        self.effort = cfg.settings.reasoning_effort
        self.prompt = cfg.parser_prompt

    def __call__(self, email: EmailIn) -> Parsed:
        text = f"From: {email.sender}\nSubject: {email.subject}\n\n{email.body}"
        response = self.client.chat.completions.parse(
            model=self.model,
            reasoning_effort=self.effort,
            messages=[{"role": "system", "content": self.prompt}, {"role": "user", "content": text}],
            response_format=Parsed,
        )
        parsed = response.choices[0].message.parsed
        if parsed is None:
            raise ValueError(response.choices[0].message.refusal or "no parse")
        return parsed
