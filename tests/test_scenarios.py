"""Exception paths, in the same story format as the timeline."""

from datetime import date

from harness import (
    Advance, Approve, Daily, Dismiss, Expect, Jump, email, entered_email, po_email, run, stripe_created, stripe_paid,
)

ACME = "no-reply@acme.coupahost.com"
D = lambda m, d: date(2027, m, d)

# An Acme invoice entered in Coupa, due 18 Jan. Story starts Mon 4 Jan.
ENTERED = [
    po_email(ACME, "PO-4471", 50000, D(12, 31)),
    stripe_created("INV-0001", "cus_acme", 20000, D(1, 4), D(1, 18), "PO-4471"),
    entered_email(ACME, "INV-0001"),
    Expect(invoices={"INV-0001": {"portal_status": "entered"}}, open=set()),
]


def test_paid_before_approval_closes_the_chaser_unsent():
    run(ENTERED + [
        Advance(15),
        Expect(today=D(1, 19), open={"INV-0001:chaser:1"}),
        stripe_paid("INV-0001", D(1, 19)),
        Expect(tasks={"INV-0001:chaser:1": "done"}, open=set()),
        # A stale click on the old Slack message: re-checked, still not sent.
        Approve("INV-0001:chaser:1"),
        Expect(tasks={"INV-0001:chaser:1": "done"}, sent=[]),
    ])


def test_skipped_week_catches_up_once():
    run(ENTERED + [
        Advance(14),
        Expect(today=D(1, 18), open={"INV-0001:chaser:-7"}),
        # The daily check didn't run for a week. Only today's chaser is due.
        Jump(7),
        Expect(today=D(1, 25), open={"INV-0001:chaser:7"}, absent=["INV-0001:chaser:1"],
               tasks={"INV-0001:chaser:-7": "done"}),
        Daily(),
        Daily(),
        Expect(open={"INV-0001:chaser:7"}, absent=["INV-0001:chaser:1"]),
        Advance(1),
        Expect(open={"INV-0001:chaser:8"}, tasks={"INV-0001:chaser:7": "done"}),
    ])


def test_skipped_days_still_flag_a_missing_confirmation():
    run([
        po_email(ACME, "PO-4471", 50000, D(12, 31)),
        stripe_created("INV-0001", "cus_acme", 20000, D(1, 4), D(2, 3), "PO-4471"),
        Jump(10),
        Daily(),
        Expect(open={"INV-0001:enter", "INV-0001:unconfirmed"}),
    ])


def test_dismissed_task_is_never_recreated():
    # Dismissing a chaser skips that day only; the next day's chaser still comes.
    run(ENTERED + [
        Advance(15),
        Dismiss("INV-0001:chaser:1"),
        Daily(),
        Expect(tasks={"INV-0001:chaser:1": "dismissed"}, open=set()),
        Advance(1),
        Expect(today=D(1, 20), open={"INV-0001:chaser:2"}, tasks={"INV-0001:chaser:1": "dismissed"}),
    ])


def test_ended_po_is_chased_daily_until_replaced():
    run([
        po_email(ACME, "PO-4471", 50000, D(1, 10)),
        Advance(7),
        Expect(today=D(1, 11), open={"PO-4471:renewal:-1"}, drafts={"PO-4471:renewal:-1": "ap@acme.example"}),
        Advance(1),
        Expect(open={"PO-4471:renewal:-2"}, tasks={"PO-4471:renewal:-1": "done"}),
        po_email(ACME, "PO-5000", 50000, D(12, 31)),
        Approve("PO-4471:renewal:-2"),
        Expect(tasks={"PO-4471:renewal:-2": "done"}, sent=[]),
        Advance(1),
        Expect(open=set()),
    ])


def test_invoice_citing_an_expired_po_is_flagged():
    run([
        po_email(ACME, "PO-4000", 50000, D(1, 2)),
        stripe_created("INV-0001", "cus_acme", 20000, D(1, 4), D(1, 18), "PO-4000"),
        Expect(invoices={"INV-0001": {"po_id": None, "po_number": "PO-4000"}}, open={"INV-0001:no_po"}),
    ])


def test_invoice_larger_than_po_remaining_is_flagged():
    run([
        po_email(ACME, "PO-4471", 30000, D(12, 31)),
        stripe_created("INV-0001", "cus_acme", 20000, D(1, 4), D(1, 18), "PO-4471"),
        stripe_created("INV-0002", "cus_acme", 20000, D(1, 4), D(1, 18), "PO-4471"),
        Expect(invoices={"INV-0001": {"po_id": "PO-4471"}, "INV-0002": {"po_id": None}},
               pos={"PO-4471": {"remaining": 1_000_000}},
               open={"INV-0001:enter", "INV-0002:no_po", "PO-4471:topup"}),
    ])


def test_invoice_citing_another_customers_po_is_flagged():
    run([
        po_email("no-reply@gamma.coupahost.com", "PO-3302", 30000, D(4, 30)),
        stripe_created("INV-0001", "cus_acme", 1000, D(1, 4), D(1, 18), "PO-3302"),
        Expect(invoices={"INV-0001": {"po_id": None}}, open={"INV-0001:no_po"}),
    ])


def test_email_naming_an_unknown_invoice_is_flagged():
    run([
        entered_email(ACME, "INV-9999", message_id="inv-9999@acme.coupahost.com"),
        Expect(emails={"inv-9999@acme.coupahost.com": "flagged"}, open={"inv-9999@acme.coupahost.com:unreadable"}),
    ])


def test_po_email_missing_its_end_date_is_flagged():
    run([
        email("po-4471@acme.coupahost.com", ACME, "Purchase Order PO-4471", "PO-4471 for GBP 50,000",
              {"kind": "po_created", "po_number": "PO-4471", "amount": 50000, "end_date": None,
               "invoice_number": None, "rejection_reason": None, "confidence": 0.9}),
        Expect(emails={"po-4471@acme.coupahost.com": "flagged"}, open={"po-4471@acme.coupahost.com:unreadable"}),
    ])


def test_newer_po_cancels_a_pending_renewal_on_approval():
    run([
        po_email(ACME, "PO-4471", 50000, D(3, 5)),
        Advance(1),
        Expect(open={"PO-4471:renewal:60"}),
        po_email(ACME, "PO-5000", 50000, D(12, 31)),
        Approve("PO-4471:renewal:60"),
        Expect(tasks={"PO-4471:renewal:60": "done"}, sent=[]),
    ])


def test_duplicate_stripe_event_is_harmless():
    run([
        po_email(ACME, "PO-4471", 50000, D(12, 31)),
        stripe_created("INV-0001", "cus_acme", 20000, D(1, 4), D(1, 18), "PO-4471"),
        stripe_created("INV-0001", "cus_acme", 20000, D(1, 4), D(1, 18), "PO-4471"),
        Expect(pos={"PO-4471": {"remaining": 3_000_000}}, open={"INV-0001:enter"}),
    ])
