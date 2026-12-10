"""The service: stores records, runs the core on each event, and carries out its effects."""

from datetime import date
from zoneinfo import ZoneInfo

from tracker import core
from tracker.adapters import MockMailer, MockSlack, clock_event
from tracker.config import load_config
from tracker.models import Event, Post, Send, SentEmail, State, Update
from tracker.store import Store


class Tracker:
    def __init__(self, customers=(), parser=None, config=None, db_path=":memory:", slack=None, mailer=None):
        self._cfg = config or load_config()
        self._tz = ZoneInfo(self._cfg.settings.timezone)
        self._store = Store(db_path)
        self._state = self._store.load()
        if not self._state.customers:
            self._state.customers = list(customers)
            self._store.save(self._state)
        self._parse = parser
        self._slack = slack or MockSlack(self._cfg.settings.slack_channel)
        self._mailer = mailer or MockMailer(self._cfg.settings.finance_address)

    @property
    def state(self) -> State:
        return self._state

    @property
    def sent(self) -> list[SentEmail]:
        return self._mailer.sent

    @property
    def slack(self) -> MockSlack:
        return self._slack

    def handle(self, event: Event | dict):
        """Every input arrives here as a standard event."""
        event = event if isinstance(event, Event) else Event.model_validate(event)
        if event.kind == "day_passed":
            today = date.fromisoformat(event.payload["today"])
        else:
            today = event.occurred_at.astimezone(self._tz).date()
        effects = core.handle(self._state, event, today, self._parse, self._cfg)
        self._store.save(self._state)
        for effect in effects:
            task = self._state.task(effect.task_id)
            if isinstance(effect, Post):
                self._slack.post(task)
            elif isinstance(effect, Update):
                self._slack.update(task)
            elif isinstance(effect, Send):
                self._mailer.send(SentEmail(task_id=task.id, to=task.email.to, subject=task.email.subject,
                                            body=task.email.body))
        return effects

    def run_daily(self, today: date):
        return self.handle(clock_event(today))
