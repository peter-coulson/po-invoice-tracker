"""Turn raw inputs into standard events, and carry out outputs (mocked: Slack and the mailer)."""

from datetime import date, datetime, time, timezone
from email import policy
from email.parser import BytesParser
from email.utils import parseaddr, parsedate_to_datetime
from functools import cache
from html.parser import HTMLParser
from zoneinfo import ZoneInfo

from tracker.config import load_config
from tracker.models import Event, SentEmail, Task

STRIPE_KINDS = {"invoice.created": "invoice_created", "invoice.paid": "invoice_paid"}
SLACK_KINDS = {"approve": "task_approved", "dismiss": "task_dismissed"}


@cache
def local() -> ZoneInfo:
    return ZoneInfo(load_config().settings.timezone)


def utc(ts: float) -> datetime:
    return datetime.fromtimestamp(float(ts), timezone.utc)


def local_date(ts: float) -> str:
    return utc(ts).astimezone(local()).date().isoformat()


# ---------- Inputs ----------


def stripe_to_event(raw: dict) -> Event:
    """A Stripe webhook event body."""
    kind = STRIPE_KINDS.get(raw.get("type"))
    if kind is None:
        raise ValueError(f"unhandled Stripe event {raw.get('type')}")
    obj = raw["data"]["object"]
    if kind == "invoice_created":
        payload = {"stripe_id": obj["id"], "number": obj["number"], "customer_id": obj["customer"],
                   "amount": obj["amount_due"], "issued": local_date(obj["created"]), "due": local_date(obj["due_date"]),
                   "po_number": (obj.get("metadata") or {}).get("po_number") or None}
    else:
        payload = {"stripe_id": obj["id"], "paid_at": utc(obj["status_transitions"]["paid_at"]).isoformat()}
    return Event(source="stripe", kind=kind, occurred_at=utc(raw["created"]), payload=payload, raw_ref=raw["id"])


class _Text(HTMLParser):
    BLOCKS = {"br", "p", "div", "tr", "table", "li", "h1", "h2", "h3", "h4"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        self.skip += tag in ("style", "script", "head")
        self.parts.append("\n" if tag in self.BLOCKS else " " if tag == "td" else "")

    def handle_endtag(self, tag):
        self.skip -= tag in ("style", "script", "head")
        self.parts.append("\n" if tag in self.BLOCKS else "")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    p = _Text()
    p.feed(html)
    lines = (" ".join(line.replace("\xa0", " ").split()) for line in "".join(p.parts).splitlines())
    return "\n".join(line for line in lines if line)


def email_to_event(raw: bytes) -> Event:
    """One email from the finance mailbox, as RFC 822 bytes."""
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    part = msg.get_body(preferencelist=("plain", "html"))
    text = "" if part is None else part.get_content()
    if part is not None and part.get_content_subtype() == "html":
        text = html_to_text(text)
    mid = str(msg["Message-ID"] or "").strip().strip("<>")
    payload = {"message_id": mid, "from": parseaddr(str(msg["From"] or ""))[1].lower(),
               "subject": str(msg["Subject"] or ""), "body": text.strip()}
    return Event(source="email", kind="email_received", occurred_at=parsedate_to_datetime(str(msg["Date"])),
                 payload=payload, raw_ref=mid)


def slack_to_event(raw: dict) -> Event:
    """A Slack block_actions payload from an Approve or Dismiss button."""
    action = raw["actions"][0]
    return Event(source="slack", kind=SLACK_KINDS[action["action_id"]], occurred_at=utc(action["action_ts"]),
                 payload={"task_id": action["value"]})


def clock_event(today: date) -> Event:
    """The daily check. In production a scheduled job sends this each morning."""
    return Event(source="clock", kind="day_passed", occurred_at=datetime.combine(today, time(6), local()),
                 payload={"today": today.isoformat()})


# ---------- Outputs (mocked) ----------


class MockSlack:
    """Records what would be posted to the channel. Each task is one message, updated in place."""

    def __init__(self, channel: str):
        self.channel = channel
        self.messages: dict[str, dict] = {}

    def post(self, task: Task):
        self.messages[task.id] = {"task_id": task.id, "text": task.message, "state": task.state}

    def update(self, task: Task):
        self.messages[task.id] = {"task_id": task.id, "text": task.message, "state": task.state}


class MockMailer:
    """Records what would be sent from the finance mailbox."""

    def __init__(self, sender: str):
        self.sender = sender
        self.sent: list[SentEmail] = []

    def send(self, email: SentEmail):
        self.sent.append(email)
