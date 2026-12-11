"""Local demo: serves the page, builds raw Stripe JSON, emails and Slack payloads from the
page's controls, and sends them through the real adapters into the tracker. Not part of the tracker:
it stands in for Stripe, the portals, Slack and the clock."""

import argparse
import json
import threading
from datetime import date, datetime, time, timedelta
from email.message import EmailMessage
from email.utils import format_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from zoneinfo import ZoneInfo

from tracker.adapters import email_to_event, slack_to_event, stripe_to_event
from tracker.app import Tracker
from tracker.config import load_config
from tracker.models import Customer

START = date(2027, 1, 4)
FIRST_PO = 4471
HERE = Path(__file__).parent
PAGE = HERE / "index.html"


class Session:
    """One demo world: the tracker plus the simulated outside world around it."""

    def __init__(self, parser, cfg=None):
        self.parser, self.cfg = parser, cfg or load_config()
        self.tz = ZoneInfo(self.cfg.settings.timezone)
        self.customers = [Customer.model_validate(c) for c in json.loads((HERE / "customers.json").read_text())]
        self.emails = {p.stem: p.read_text().strip() for p in sorted((HERE / "emails").glob("*.txt"))}
        self.lock = threading.Lock()
        self.reset()

    # ---------- The outside world ----------

    def reset(self):
        self.tracker = Tracker(customers=self.customers, parser=self.parser, config=self.cfg)
        self.today, self.tick = START, 0
        self.next_invoice, self.next_po = 1, FIRST_PO
        self.sends_from = {c.id: c.portal_senders[0] for c in self.customers}  # where each portal really sends from

    def now(self) -> datetime:
        self.tick += 1
        return datetime.combine(self.today, time(9), self.tz) + timedelta(minutes=self.tick)

    def customer(self, customer_id) -> Customer:
        return next(c for c in self.customers if c.id == customer_id)

    def invoice(self, invoice_id):
        return self.tracker.state.invoice(invoice_id)

    def email(self, sender, subject, body):
        when = self.now()
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = sender, self.cfg.settings.finance_address, subject
        msg["Date"] = format_datetime(when)
        msg["Message-ID"] = f"<demo-{self.tick}.{when:%Y%m%d}@{sender.rpartition('@')[2] or 'unknown'}>"
        msg.set_content(body or " ")
        self.tracker.handle(email_to_event(bytes(msg)))

    def portal_email(self, customer, template, sender=None, **ctx):
        ctx |= {"customer": customer.name, "portal": self.cfg.settings.portal_names[customer.portal]}
        head, _, body = self.emails[template].format_map(ctx).partition("\n\n")
        self.email(sender or self.sends_from[customer.id], head.removeprefix("Subject:").strip(), body)

    def stripe(self, type_, obj):
        when = self.now()
        self.tracker.handle(stripe_to_event({"id": f"evt_demo{self.tick}", "object": "event", "type": type_,
                                             "created": int(when.timestamp()), "data": {"object": obj}}))
        return when

    def slack(self, action, task_id):
        ts = self.now().timestamp()
        self.tracker.handle(slack_to_event({"type": "block_actions", "user": {"id": "U0FINANCE"},
                                            "actions": [{"action_id": action, "value": task_id,
                                                         "action_ts": f"{ts:.6f}"}]}))

    # ---------- Controls (one per button) ----------

    def do_reset(self):
        self.reset()

    def do_advance(self, days=1):
        for _ in range(int(days)):
            self.today += timedelta(days=1)
            self.tick = 0
            self.tracker.run_daily(self.today)

    def do_issue_po(self, customer_id, amount, end_days, sender=None):
        customer, number = self.customer(customer_id), f"PO-{self.next_po}"
        self.next_po += 1
        end = self.today + timedelta(days=int(end_days))
        self.portal_email(customer, "po", sender, po_number=number, amount=f"{float(amount):,.2f}",
                          po_end=f"{end.day} {end:%b %Y}")

    def do_create_invoice(self, customer_id, amount, due_days, po_number=None):
        number = f"INV-{self.next_invoice:04d}"
        self.next_invoice += 1
        when = self.now()
        due = datetime.combine(self.today + timedelta(days=int(due_days)), time(12), self.tz)
        po = (po_number or "").strip().upper()
        self.stripe("invoice.created", {
            "id": "in_demo" + number[-4:], "object": "invoice", "number": number, "customer": customer_id,
            "amount_due": round(float(amount) * 100), "currency": "gbp", "created": int(when.timestamp()),
            "due_date": int(due.timestamp()), "status": "open", "metadata": {"po_number": po} if po else {},
        })

    def do_enter(self, invoice_id, sender=None):
        inv = self.invoice(invoice_id)
        self.portal_email(self.customer(inv.customer_id), "entered", sender, invoice_number=inv.number,
                          po_number=inv.po_id or "", amount=f"{inv.amount / 100:,.2f}")

    def do_reject(self, invoice_id, reason="", sender=None):
        inv = self.invoice(invoice_id)
        self.portal_email(self.customer(inv.customer_id), "rejected", sender, invoice_number=inv.number,
                          po_number=inv.po_id or "", reason=reason.strip() or "Tax code missing")

    def do_pay(self, invoice_id):
        inv = self.invoice(invoice_id)
        when = self.now()
        self.stripe("invoice.paid", {"id": inv.stripe_id, "object": "invoice", "number": inv.number,
                                     "customer": inv.customer_id, "amount_paid": inv.amount, "currency": "gbp",
                                     "status": "paid", "status_transitions": {"paid_at": int(when.timestamp())}})

    def do_send_email(self, sender="", subject="", body=""):
        self.email(sender.strip(), subject, body)

    def do_set_sends_from(self, customer_id, sender):
        self.sends_from[customer_id] = sender.strip().lower()

    def do_approve(self, task_id):
        self.slack("approve", task_id)

    def do_dismiss(self, task_id):
        self.slack("dismiss", task_id)

    def do_example(self):
        """The start of the Acme story, plus Beta's invoice that has no PO."""
        self.reset()
        self.do_issue_po("cus_acme", 50000, 361)
        self.do_create_invoice("cus_acme", 20000, 14, "PO-4471")
        self.do_advance(1)
        self.do_enter("INV-0001")
        self.do_advance(6)
        self.do_create_invoice("cus_beta", 8000, 30)
        self.do_advance(8)

    # ---------- What the page shows ----------

    def view(self, since=0) -> dict:
        s = self.tracker.state
        emails = [{**e.payload, "id": e.id, "occurred_at": e.occurred_at.isoformat(), "day": self.day(e.occurred_at),
                   "outcome": e.outcome, "parsed": e.parsed, "refs": e.refs}
                  for e in s.events if e.kind == "email_received"]
        events = [e.model_dump(mode="json") | {"day": self.day(e.occurred_at)} for e in s.events if e.kind != "day_passed"]
        return {
            "today": self.today.isoformat(),
            "settings": {"confirm_days": self.cfg.settings.confirm_days, "slack_channel": self.cfg.settings.slack_channel,
                         "finance_address": self.cfg.settings.finance_address,
                         "portal_names": self.cfg.settings.portal_names,
                         "currency_symbol": self.cfg.settings.currency_symbol},
            "customers": [c.model_dump() | {"sends_from": self.sends_from[c.id]} for c in self.customers],
            "pos": [p.model_dump(mode="json") | {"remaining": s.remaining(p.id)} for p in s.pos],
            "invoices": [i.model_dump(mode="json") for i in s.invoices],
            "tasks": [t.model_dump(mode="json") for t in s.tasks],
            "emails": emails,
            "events": events,
            "sent": [m.model_dump() for m in self.tracker.sent],
            "since": since,
        }

    def day(self, when: datetime) -> str:
        return when.astimezone(self.tz).date().isoformat()

    def act(self, action: str, body: dict) -> dict:
        with self.lock:
            since = len(self.tracker.state.events)
            getattr(self, "do_" + action)(**body)
            return self.view(since if action not in ("reset", "example") else 0)


def make_server(host="127.0.0.1", port=8000, parser=None):
    if parser is None:
        from tracker.parser import OpenAIParser

        parser = OpenAIParser(load_config())
    session = Session(parser)

    class Handler(BaseHTTPRequestHandler):
        def reply(self, status, body: bytes, kind="application/json"):
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path in ("/", "/index.html"):
                return self.reply(200, PAGE.read_bytes(), "text/html; charset=utf-8")
            if self.path == "/api/state":
                with session.lock:
                    return self.reply(200, json.dumps(session.view(len(session.tracker.state.events))).encode())
            self.reply(404, b"{}")

        def do_POST(self):
            action = self.path.removeprefix("/api/")
            if not hasattr(session, "do_" + action):
                return self.reply(404, b"{}")
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                self.reply(200, json.dumps(session.act(action, body)).encode())
            except Exception as e:
                self.reply(400, json.dumps({"error": f"{type(e).__name__}: {e}"}).encode())

        def log_message(self, *args):
            pass

    return ThreadingHTTPServer((host, port), Handler)


def main():
    args = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    args.add_argument("--port", type=int, default=8000)
    port = args.parse_args().port
    server = make_server(port=port)
    print(f"Demo at http://localhost:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
