"""The rules. Pure: takes the date as input and does no I/O."""

from datetime import date

from tracker.models import Effect, Event, State


def handle(state: State, event: Event, today: date, parse, cfg) -> list[Effect]:
    raise NotImplementedError


def run_daily(state: State, today: date, cfg) -> list[Effect]:
    raise NotImplementedError


def render(template: str, ctx: dict) -> str:
    raise NotImplementedError
