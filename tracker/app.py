"""The service: stores records, runs the core on each event, and dispatches effects."""

from datetime import date

from tracker.models import Event


class Tracker:
    def __init__(self, customers=(), parser=None, config=None, db_path=":memory:"):
        raise NotImplementedError

    def handle(self, event: Event | dict):
        raise NotImplementedError

    def run_daily(self, today: date):
        raise NotImplementedError
