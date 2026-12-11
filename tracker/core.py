"""The rules. Pure: takes the date as input and does no I/O.

handle() applies one event to the state; run_daily() applies the day-count rules.
Both mutate the state and return effects for the service to carry out.
"""

from datetime import date, timedelta
from email.utils import parseaddr

from tracker.models import (
    Customer, Draft, Effect, EmailIn, Event, Invoice, Parsed, Post, PurchaseOrder, Send, State, Task, Update,
)

TO_CUSTOMER = {"chaser", "topup", "renewal"}


# ---------- Wording ----------


def render(template: str, ctx: dict) -> str:
    return template.format_map(ctx)


def money(pence: int, cfg) -> str:
    sym = cfg.settings.currency_symbol
    return f"{sym}{pence // 100:,}" if pence % 100 == 0 else f"{sym}{pence / 100:,.2f}"


def day(d: date) -> str:
    return f"{d.day} {d:%b %Y}"


def context(state: State, cfg, customer: Customer, invoice: Invoice | None = None,
            po: PurchaseOrder | None = None, **extra) -> dict:
    owner_name, _ = parseaddr(customer.owner)
    ctx = {
        "customer": customer.name,
        "portal": cfg.settings.portal_names[customer.portal],
        "billing_contact": customer.billing_contact,
        "owner_name": owner_name,
        "owner_first": owner_name.split()[0],
        "finance_address": cfg.settings.finance_address,
        "confirm_days": cfg.settings.confirm_days,
    }
    if invoice:
        ctx |= {"invoice_number": invoice.number, "amount": money(invoice.amount, cfg), "issued": day(invoice.issued),
                "due": day(invoice.due), "po_number": invoice.po_id or invoice.po_number}
    if po:
        ctx |= {"po_number": po.po_number, "po_amount": money(po.amount, cfg),
                "po_remaining": money(state.remaining(po.id), cfg), "po_end": day(po.end_date)}
    return ctx | extra


def draft(cfg, template: str, ctx: dict, to: str) -> Draft:
    head, _, body = render(cfg.templates[template], ctx).partition("\n\n")
    return Draft(to=to, subject=head.removeprefix("Subject:").strip(), body=body.strip())


# ---------- Tasks ----------


class Run:
    """One call into the core: the state, the date, config, and the effects so far."""

    def __init__(self, state: State, today: date, cfg):
        self.state, self.today, self.cfg = state, today, cfg
        self.effects: list[Effect] = []

    def add(self, id: str, kind: str, customer: Customer, template: str, ctx: dict, *, invoice=None, po=None,
            email_id=None, email: Draft | None = None) -> Task | None:
        """Create a task once. An existing task with this key, in any state, blocks it."""
        if self.state.task(id):
            return None
        task = Task(id=id, kind=kind, customer_id=customer.id, po_id=po and po.id, invoice_id=invoice and invoice.id,
                    email_id=email_id, created=self.today, message=render(self.cfg.templates[template], ctx),
                    email=email)
        self.state.tasks.append(task)
        self.effects.append(Post(task_id=id))
        return task

    def replace(self, id: str, kind: str, customer: Customer, template: str, ctx: dict, **refs):
        """Add the next task in a series and close the open one it replaces."""
        new = self.add(id, kind, customer, template, ctx, **refs)
        for task in self.state.tasks:
            if new and task is not new and task.kind == kind and (task.invoice_id, task.po_id) == (new.invoice_id, new.po_id):
                self.close(task, "replaced")

    def close(self, task: Task | None, note: str, state: str = "done"):
        if task is None or task.state != "open":
            return
        task.state, task.note = state, note
        self.effects.append(Update(task_id=task.id))

    def close_for_invoice(self, invoice: Invoice, kinds: set[str] | None, note: str):
        for task in self.state.tasks:
            if task.invoice_id == invoice.id and (kinds is None or task.kind in kinds):
                self.close(task, note)


def series_number(task: Task) -> int:
    return int(task.id.rsplit(":", 1)[-1])


def superseded(state: State, po: PurchaseOrder) -> bool:
    return any(p.customer_id == po.customer_id and p.end_date > po.end_date for p in state.pos)


def still_needed(state: State, task: Task) -> bool:
    """The same check when a customer message is created and when it is approved."""
    if task.kind == "chaser":
        return state.invoice(task.invoice_id).paid_at is None
    return not superseded(state, state.po(task.po_id))


# ---------- Matching invoices to POs ----------


def po_problem(state: State, invoice: Invoice, po: PurchaseOrder | None) -> str | None:
    if po is None or po.customer_id != invoice.customer_id:
        return "missing" if invoice.po_number is None else "unknown"
    if po.end_date < invoice.issued:
        return "expired"
    if state.remaining(po.id) < invoice.amount:
        return "short"
    return None


def link(run: Run, invoice: Invoice, po: PurchaseOrder):
    state, customer = run.state, run.state.customer(invoice.customer_id)
    invoice.po_id = po.id
    run.close(state.task(f"{invoice.id}:no_po"), "matched")
    run.add(f"{invoice.id}:enter", "enter", customer, "slack_enter", context(state, run.cfg, customer, invoice, po),
            invoice=invoice, po=po)
    if state.remaining(po.id) < invoice.amount and not superseded(state, po):
        ctx = context(state, run.cfg, customer, invoice, po)
        run.add(f"{po.id}:topup", "topup", customer, "slack_topup", ctx, po=po,
                email=draft(run.cfg, "topup", ctx, customer.billing_contact))


# ---------- Event handlers ----------


def invoice_created(run: Run, event: Event, parse):
    p, state = event.payload, run.state
    customer = state.customer(p["customer_id"])
    if customer is None or state.invoice(p["number"]):
        event.outcome = "ignored"  # not a portal customer, or a repeat
        return
    invoice = Invoice(id=p["number"], stripe_id=p["stripe_id"], number=p["number"], customer_id=customer.id,
                      po_number=p.get("po_number"), amount=p["amount"], issued=p["issued"], due=p["due"])
    state.invoices.append(invoice)
    event.refs = [invoice.id]
    po = state.po(invoice.po_number)
    why = po_problem(state, invoice, po)
    if why:
        event.outcome = "no_po"
        run.add(f"{invoice.id}:no_po", "no_po", customer, f"slack_no_po_{why}",
                context(state, run.cfg, customer, invoice, po if why != "unknown" else None), invoice=invoice)
    else:
        event.outcome = "matched"
        link(run, invoice, po)


def invoice_paid(run: Run, event: Event, parse):
    invoice = next((i for i in run.state.invoices if i.stripe_id == event.payload["stripe_id"]), None)
    if invoice is None:
        event.outcome = "ignored"
        return
    invoice.paid_at = run.today
    event.outcome, event.refs = "paid", [invoice.id]
    run.close_for_invoice(invoice, None, "paid")


def email_received(run: Run, event: Event, parse):
    state, cfg = run.state, run.cfg
    email = EmailIn.model_validate(event.payload)
    sender = email.sender.strip().lower()
    customer = next((c for c in state.customers if sender in (s.lower() for s in c.portal_senders)), None)
    if customer is None:
        event.outcome = "ignored"  # only stored portal addresses reach the parser
        return

    def flag(template: str, **extra):
        event.outcome = "flagged"
        ctx = context(state, cfg, customer, subject=email.subject, sender=email.sender, **extra)
        run.add(f"{email.message_id}:unreadable", "unreadable", customer, template, ctx, email_id=email.message_id)

    try:
        parsed: Parsed = parse(email)
    except Exception:
        return flag("slack_unreadable")
    event.parsed = parsed.model_dump(mode="json")
    if parsed.confidence < cfg.settings.confidence_threshold:
        return flag("slack_unreadable")
    if parsed.kind == "other":
        event.outcome = "ignored"
        return

    if parsed.kind == "po_created":
        if not (parsed.po_number and parsed.amount and parsed.end_date):
            return flag("slack_incomplete")
        if state.po(parsed.po_number):
            return flag("slack_po_exists", po_number=parsed.po_number)
        po = PurchaseOrder(id=parsed.po_number, customer_id=customer.id, po_number=parsed.po_number,
                           amount=round(parsed.amount * 100), end_date=parsed.end_date, source_email=email.message_id)
        state.pos.append(po)
        event.outcome, event.refs = "read", [po.id]
        for invoice in state.invoices:
            waiting = invoice.customer_id == customer.id and invoice.po_id is None and invoice.paid_at is None
            if waiting and invoice.po_number in (None, po.po_number) and not po_problem(state, invoice, po):
                link(run, invoice, po)
                event.refs.append(invoice.id)
        return

    invoice = state.invoice(parsed.invoice_number)
    if invoice is None or invoice.customer_id != customer.id:
        return flag("slack_unmatched", invoice_number=parsed.invoice_number or "?")
    event.outcome, event.refs = "read", [invoice.id]
    if parsed.kind == "invoice_entered":
        invoice.portal_status = "entered"
        run.close_for_invoice(invoice, {"enter", "unconfirmed", "rejected"}, "confirmed")
    else:
        invoice.portal_status = "rejected"
        run.close_for_invoice(invoice, {"enter", "unconfirmed"}, "rejected")
        n = sum(t.kind == "rejected" and t.invoice_id == invoice.id for t in state.tasks) + 1
        run.add(f"{invoice.id}:rejected:{n}", "rejected", customer, "slack_rejected",
                context(state, cfg, customer, invoice, reason=parsed.rejection_reason or "?"),
                invoice=invoice, email_id=email.message_id)


def task_approved(run: Run, event: Event, parse):
    task = run.state.task(event.payload["task_id"])
    event.refs = [event.payload["task_id"]]
    if task is None or task.state != "open":
        event.outcome = "stale"
        return
    if task.kind not in TO_CUSTOMER:
        event.outcome = "done"
        return run.close(task, "marked_done")
    if not still_needed(run.state, task):
        event.outcome = "not_needed"
        return run.close(task, "not_needed")
    task.state, task.sent_on = "approved", run.today
    event.outcome = "sent"
    run.effects += [Send(task_id=task.id), Update(task_id=task.id)]


def task_dismissed(run: Run, event: Event, parse):
    task = run.state.task(event.payload["task_id"])
    event.refs = [event.payload["task_id"]]
    event.outcome = "dismissed" if task and task.state == "open" else "stale"
    run.close(task, "dismissed", state="dismissed")


def day_passed(run: Run, event: Event, parse):
    daily(run)
    event.outcome = "checked"


HANDLERS = {
    "invoice_created": invoice_created,
    "invoice_paid": invoice_paid,
    "email_received": email_received,
    "task_approved": task_approved,
    "task_dismissed": task_dismissed,
    "day_passed": day_passed,
}


# ---------- Day-count rules ----------


def daily(run: Run):
    """A rule fires once its threshold has passed and its task doesn't exist yet. In a
    series, only the latest passed threshold fires, so a missed week catches up once.
    Chasers go daily once an invoice is overdue, and renewals once a PO has ended."""
    state, cfg, today = run.state, run.cfg, run.today
    s = cfg.settings

    for invoice in state.invoices:
        if invoice.paid_at is not None or invoice.po_id is None:
            continue
        customer, po = state.customer(invoice.customer_id), state.po(invoice.po_id)
        enter = state.task(f"{invoice.id}:enter")
        if invoice.portal_status == "awaiting_entry" and enter and today >= enter.created + timedelta(days=s.confirm_days):
            run.add(f"{invoice.id}:unconfirmed", "unconfirmed", customer, "slack_unconfirmed",
                    context(state, cfg, customer, invoice, po), invoice=invoice)
        if invoice.portal_status != "entered":
            continue  # chase only what the portal has confirmed
        late = (today - invoice.due).days
        step = late if late >= max(s.chaser_days) else max((d for d in s.chaser_days if late >= d), default=None)
        if step is None:
            continue
        to_owner = step >= s.chaser_owner_days
        to = parseaddr(customer.owner)[1] if to_owner else customer.billing_contact
        kind = "owner_chaser" if to_owner else "reminder" if step < 0 else "chaser"
        ctx = context(state, cfg, customer, invoice, po, days_late=step, to=to)
        run.replace(f"{invoice.id}:chaser:{step}", "chaser", customer, "slack_" + kind, ctx, invoice=invoice, po=po,
                    email=draft(cfg, kind, ctx, to))

    for po in state.pos:
        left = (po.end_date - today).days
        passed = [d for d in s.renewal_days if 0 <= left <= d]
        if (left >= 0 and not passed) or superseded(state, po):
            continue
        step = left if left < 0 else min(passed)  # daily once the PO has ended
        done = [series_number(t) for t in state.tasks if t.kind == "renewal" and t.po_id == po.id]
        if any(k <= step for k in done):
            continue
        customer = state.customer(po.customer_id)
        kind = "renewal_lapsed" if left < 0 else "renewal"
        ctx = context(state, cfg, customer, po=po)
        run.replace(f"{po.id}:renewal:{step}", "renewal", customer, "slack_" + kind, ctx, po=po,
                    email=draft(cfg, kind, ctx, customer.billing_contact))


# ---------- Entry points ----------


def handle(state: State, event: Event, today: date, parse, cfg) -> list[Effect]:
    run = Run(state, today, cfg)
    event = event.model_copy(update={"id": len(state.events) + 1})
    state.events.append(event)
    HANDLERS[event.kind](run, event, parse)
    return run.effects


def run_daily(state: State, today: date, cfg) -> list[Effect]:
    run = Run(state, today, cfg)
    daily(run)
    return run.effects
