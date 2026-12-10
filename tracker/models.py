"""Records, events and effects. Amounts are integer pence, as in Stripe."""

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

Portal = Literal["coupa", "ariba"]
PortalStatus = Literal["awaiting_entry", "entered", "rejected"]
TaskState = Literal["open", "approved", "dismissed", "done"]
EmailKind = Literal["po_created", "invoice_entered", "invoice_rejected", "other"]


class Customer(BaseModel):
    id: str  # Stripe customer id
    name: str
    portal: Portal
    portal_senders: list[str]
    billing_contact: str
    owner: str  # "Name <email>"


class PurchaseOrder(BaseModel):
    id: str  # the PO number
    customer_id: str
    po_number: str
    amount: int
    end_date: date
    source_email: str | None = None


class Invoice(BaseModel):
    id: str  # the invoice number
    stripe_id: str
    number: str
    customer_id: str
    po_number: str | None = None  # as cited on the Stripe invoice
    po_id: str | None = None  # the PO it was matched to
    amount: int
    issued: date
    due: date
    portal_status: PortalStatus = "awaiting_entry"
    paid_at: date | None = None


class Draft(BaseModel):
    to: str
    subject: str
    body: str


class Task(BaseModel):
    id: str  # unique key, e.g. INV-0001:chaser:2
    kind: str
    customer_id: str
    po_id: str | None = None
    invoice_id: str | None = None
    email_id: str | None = None  # message id of the email it came from
    created: date
    state: TaskState = "open"
    message: str  # the Slack text
    email: Draft | None = None  # set for messages to a customer or owner
    note: str | None = None  # why it closed
    sent_on: date | None = None


class Event(BaseModel):
    id: int | None = None
    source: Literal["stripe", "email", "slack", "clock"]
    kind: str
    occurred_at: datetime
    payload: dict[str, Any]
    raw_ref: str | None = None
    parsed: dict[str, Any] | None = None
    outcome: str | None = None
    refs: list[str] = Field(default_factory=list)


class EmailIn(BaseModel):
    """The payload of an email_received event."""

    message_id: str
    sender: str = Field(alias="from")
    subject: str
    body: str

    model_config = {"populate_by_name": True}


class Parsed(BaseModel):
    """What the parser reads from one email. It reads; it doesn't decide."""

    kind: EmailKind
    po_number: str | None
    amount: float | None  # pounds, as written
    end_date: date | None
    invoice_number: str | None
    rejection_reason: str | None
    confidence: float


class SentEmail(BaseModel):
    task_id: str
    to: str
    subject: str
    body: str


class Post(BaseModel):
    """Post a task to Slack."""

    task_id: str


class Update(BaseModel):
    """Update a task's Slack message after its state changed."""

    task_id: str


class Send(BaseModel):
    """Send an approved message."""

    task_id: str


Effect = Post | Update | Send


class State(BaseModel):
    customers: list[Customer] = Field(default_factory=list)
    pos: list[PurchaseOrder] = Field(default_factory=list)
    invoices: list[Invoice] = Field(default_factory=list)
    tasks: list[Task] = Field(default_factory=list)
    events: list[Event] = Field(default_factory=list)

    def customer(self, id: str) -> Customer | None:
        return next((c for c in self.customers if c.id == id), None)

    def po(self, id: str | None) -> PurchaseOrder | None:
        return next((p for p in self.pos if p.id == id), None)

    def invoice(self, id: str | None) -> Invoice | None:
        return next((i for i in self.invoices if i.id == id), None)

    def task(self, id: str) -> Task | None:
        return next((t for t in self.tasks if t.id == id), None)

    def remaining(self, po_id: str) -> int:
        po = self.po(po_id)
        return po.amount - sum(i.amount for i in self.invoices if i.po_id == po_id)

    def email_event(self, message_id: str) -> Event | None:
        return next(
            (e for e in self.events if e.kind == "email_received" and e.payload.get("message_id") == message_id),
            None,
        )
