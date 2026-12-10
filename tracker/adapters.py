"""Turn raw inputs into standard events, and send outputs."""

from datetime import date


def stripe_to_event(raw: dict):
    raise NotImplementedError


def email_to_event(raw: bytes):
    raise NotImplementedError


def slack_to_event(raw: dict):
    raise NotImplementedError


def clock_event(today: date):
    raise NotImplementedError
