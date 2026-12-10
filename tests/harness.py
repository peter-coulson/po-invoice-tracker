"""Runs a story: a list of steps that feed events in and check the result.

Steps: an event (a fixture by name, or inline), Advance (run the daily check
for each day), Jump (move the clock and run it once), Daily (run it again on
the same day), Approve and Dismiss (Slack clicks), and Expect checkpoints.

Two modes. "events" feeds standard event JSON and a fake parser. "raw" feeds
raw Stripe JSON, .eml files and Slack payloads through the real adapters.
"""

import json
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from tracker.adapters import email_to_event, slack_to_event, stripe_to_event
from tracker.app import Tracker
from tracker.models import Customer, EmailIn, Event, Parsed

FIXTURES = Path(__file__).parent / "fixtures"
UK = ZoneInfo("Europe/London")
START = date(2027, 1, 4)


def at(day: date, hour: int = 9) -> datetime:
    return datetime.combine(day, time(hour), UK)


def customers() -> list[Customer]:
    return [Customer.model_validate(c) for c in json.loads((FIXTURES / "customers.json").read_text())]


def pence(pounds: float) -> int:
    return round(pounds * 100)


# ---------- Steps ----------


@dataclass
class Fixture:
    name: str


@dataclass
class Inline:
    event: dict
    parsed: dict | None = None  # what the fake parser returns for this email


@dataclass
class Advance:
    days: int


@dataclass
class Jump:
    days: int


@dataclass
class Daily:
    pass


@dataclass
class Approve:
    task_id: str


@dataclass
class Dismiss:
    task_id: str


@dataclass
class Expect:
    open: set[str] | None = None  # exactly these tasks are open
    tasks: dict[str, str] = field(default_factory=dict)  # task id -> state
    absent: list[str] = field(default_factory=list)  # these tasks don't exist
    invoices: dict[str, dict] = field(default_factory=dict)  # number -> fields
    pos: dict[str, dict] = field(default_factory=dict)  # number -> fields; "remaining" is derived
    emails: dict[str, str] = field(default_factory=dict)  # message id -> outcome
    not_parsed: list[str] = field(default_factory=list)  # message ids the parser never saw
    drafts: dict[str, str] = field(default_factory=dict)  # task id -> draft recipient
    sent: list[tuple[str, str]] | None = None  # all emails sent so far: (task id, to)
    today: date | None = None


# ---------- Inline event builders ----------


def stripe_created(number, customer_id, amount, issued, due, po_number=None) -> Inline:
    return Inline({
        "source": "stripe", "kind": "invoice_created",
        "payload": {"stripe_id": "in_" + number.replace("-", ""), "number": number, "customer_id": customer_id,
                    "amount": pence(amount), "issued": issued.isoformat(), "due": due.isoformat(), "po_number": po_number},
    })


def stripe_paid(number, paid_on) -> Inline:
    return Inline({
        "source": "stripe", "kind": "invoice_paid",
        "payload": {"stripe_id": "in_" + number.replace("-", ""), "paid_at": at(paid_on, 14).isoformat()},
    })


def email(message_id, sender, subject, body, parsed=None) -> Inline:
    return Inline(
        {"source": "email", "kind": "email_received",
         "payload": {"message_id": message_id, "from": sender, "subject": subject, "body": body}},
        parsed,
    )


def po_email(customer_sender, po_number, amount, end_date, message_id=None) -> Inline:
    mid = message_id or f"{po_number.lower()}@portal.example"
    return email(mid, customer_sender, f"Purchase Order {po_number}", f"PO {po_number}, GBP {amount}, ends {end_date}",
                 {"kind": "po_created", "po_number": po_number, "amount": amount, "end_date": end_date.isoformat(),
                  "invoice_number": None, "rejection_reason": None, "confidence": 0.97})


def entered_email(customer_sender, invoice_number, message_id=None) -> Inline:
    mid = message_id or f"{invoice_number.lower()}-entered@portal.example"
    return email(mid, customer_sender, f"Invoice {invoice_number} submitted", f"Invoice {invoice_number} submitted.",
                 {"kind": "invoice_entered", "po_number": None, "amount": None, "end_date": None,
                  "invoice_number": invoice_number, "rejection_reason": None, "confidence": 0.96})


# ---------- Parsers ----------


class FakeParser:
    """Returns the expected fields for each known email. Fails on any other."""

    def __init__(self, table: dict[str, dict]):
        self.table = dict(table)
        self.calls: list[str] = []

    def __call__(self, email: EmailIn) -> Parsed:
        self.calls.append(email.message_id)
        if email.message_id not in self.table:
            raise AssertionError(f"fake parser has no entry for {email.message_id}")
        return Parsed.model_validate(self.table[email.message_id])


class Recording:
    """Wraps a real parser to record which emails reached it."""

    def __init__(self, parser):
        self.parser = parser
        self.calls: list[str] = []

    def __call__(self, email: EmailIn) -> Parsed:
        self.calls.append(email.message_id)
        return self.parser(email)


# ---------- Runner ----------


def load_fixture(name: str, mode: str) -> Event:
    if mode == "events":
        return Event.model_validate_json((FIXTURES / "events" / f"{name}.json").read_text())
    eml = FIXTURES / "raw" / f"{name}.eml"
    if eml.exists():
        return email_to_event(eml.read_bytes())
    return stripe_to_event(json.loads((FIXTURES / "raw" / f"{name}.json").read_text()))


def slack_click(action: str, task_id: str, today: date, mode: str) -> Event | dict:
    when = at(today, 11)
    if mode == "events":
        kind = "task_approved" if action == "approve" else "task_dismissed"
        return {"source": "slack", "kind": kind, "occurred_at": when.isoformat(), "payload": {"task_id": task_id}}
    return slack_to_event({
        "type": "block_actions",
        "user": {"id": "U0FINANCE", "username": "finance"},
        "actions": [{"action_id": action, "value": task_id, "action_ts": f"{when.timestamp():.6f}"}],
    })


def run(steps, mode: str = "events", parser=None, parses: dict | None = None, start: date = START, config=None):
    """Run a story. Returns (tracker, parser)."""
    if parser is None:
        parser = FakeParser(parses or {})
    tracker = Tracker(customers=customers(), parser=parser, config=config)
    today = start
    for n, step in enumerate(steps):
        where = f"step {n} ({type(step).__name__}) on {today}"
        if isinstance(step, Fixture):
            event = load_fixture(step.name, mode)
            assert event.occurred_at.astimezone(UK).date() == today, f"{where}: {step.name} is dated {event.occurred_at}"
            tracker.handle(event)
        elif isinstance(step, Inline):
            if step.parsed is not None:
                parser.table[step.event["payload"]["message_id"]] = step.parsed
            tracker.handle({"occurred_at": at(today).isoformat(), **step.event})
        elif isinstance(step, Advance):
            for _ in range(step.days):
                today += timedelta(days=1)
                tracker.run_daily(today)
        elif isinstance(step, Jump):
            today += timedelta(days=step.days)
            tracker.run_daily(today)
        elif isinstance(step, Daily):
            tracker.run_daily(today)
        elif isinstance(step, Approve):
            tracker.handle(slack_click("approve", step.task_id, today, mode))
        elif isinstance(step, Dismiss):
            tracker.handle(slack_click("dismiss", step.task_id, today, mode))
        elif isinstance(step, Expect):
            check(tracker, parser, step, today, where)
        else:
            raise TypeError(step)
    return tracker, parser


def check(tracker, parser, exp: Expect, today: date, where: str):
    s = tracker.state
    if exp.today is not None:
        assert today == exp.today, f"{where}: story is on {today}, expected {exp.today}"
    if exp.open is not None:
        got = {t.id for t in s.tasks if t.state == "open"}
        assert got == set(exp.open), f"{where}: open tasks {sorted(got)}, expected {sorted(exp.open)}"
    for tid, state in exp.tasks.items():
        task = s.task(tid)
        assert task is not None, f"{where}: no task {tid}"
        assert task.state == state, f"{where}: {tid} is {task.state}, expected {state}"
    for tid in exp.absent:
        assert s.task(tid) is None, f"{where}: task {tid} should not exist"
    for num, fields in exp.invoices.items():
        inv = s.invoice(num)
        assert inv is not None, f"{where}: no invoice {num}"
        got = inv.model_dump(mode="json")
        for k, v in fields.items():
            assert got[k] == v, f"{where}: {num}.{k} is {got[k]!r}, expected {v!r}"
    for num, fields in exp.pos.items():
        po = s.po(num)
        assert po is not None, f"{where}: no PO {num}"
        got = po.model_dump(mode="json") | {"remaining": s.remaining(num)}
        for k, v in fields.items():
            assert got[k] == v, f"{where}: {num}.{k} is {got[k]!r}, expected {v!r}"
    for mid, outcome in exp.emails.items():
        ev = s.email_event(mid)
        assert ev is not None, f"{where}: no email {mid}"
        assert ev.outcome == outcome, f"{where}: email {mid} outcome {ev.outcome}, expected {outcome}"
    for mid in exp.not_parsed:
        assert mid not in parser.calls, f"{where}: {mid} reached the parser"
        assert s.email_event(mid).parsed is None, f"{where}: {mid} has parsed fields"
    for tid, to in exp.drafts.items():
        task = s.task(tid)
        assert task is not None and task.email is not None, f"{where}: {tid} has no draft"
        assert task.email.to == to, f"{where}: {tid} goes to {task.email.to}, expected {to}"
    if exp.sent is not None:
        got = [(m.task_id, m.to) for m in tracker.sent]
        assert got == list(exp.sent), f"{where}: sent {got}, expected {list(exp.sent)}"
