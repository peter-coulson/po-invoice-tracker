"""Three customers over four months, from PO to payment.

Acme (Coupa): PO, invoice, entry prompt, confirmation; a reminder 7 days before
due; unpaid, so a chaser every day from day 1, to the account owner from day 14;
then paid. Each new chaser replaces the last unapproved one.
Beta (Ariba): invoice with no PO is flagged; the PO arrives and it's matched;
rejected with a reason; resubmitted and confirmed. A later invoice is never
confirmed and is flagged after 3 days.
Gamma (Coupa): the PO runs low, so a top-up request; the PO end date nears, so
renewal requests at 60, 30, 14, 7, 3 and 1 days, then daily once it has ended.
Noise: a human reply is ignored unparsed, a garbled portal email is flagged,
an irrelevant portal email is ignored.
"""

import json
from datetime import date

import pytest

from harness import FIXTURES, Advance, Approve, Dismiss, Expect, Fixture, Recording, run

ACME_AP, GAMMA_AP = "ap@acme.example", "ap@gamma.example"
SAM = "sam.lee@coloop.example"
GARBLED = "notif-99120@acme.coupahost.com"

STORY = [
    # ---- Mon 4 Jan: Acme issues a PO, then CoLoop invoices against it ----
    Fixture("acme_po"),
    Expect(pos={"PO-4471": {"customer_id": "cus_acme", "amount": 5_000_000, "end_date": "2027-12-31"}},
           emails={"po-4471.20270104@acme.coupahost.com": "read"}, open=set()),
    Fixture("acme_inv1_created"),
    Expect(invoices={"INV-0001": {"po_id": "PO-4471", "portal_status": "awaiting_entry", "due": "2027-01-18"}},
           pos={"PO-4471": {"remaining": 3_000_000}},
           open={"INV-0001:enter"}),

    # ---- 5 Jan: Coupa confirms entry ----
    Advance(1),
    Fixture("acme_inv1_entered"),
    Expect(today=date(2027, 1, 5),
           invoices={"INV-0001": {"portal_status": "entered"}},
           tasks={"INV-0001:enter": "done"}, open=set()),

    # ---- 11 Jan: Beta invoice with no PO ----
    Advance(6),
    Fixture("beta_inv2_created"),
    Expect(invoices={"INV-0002": {"po_id": None, "po_number": None}},
           open={"INV-0002:no_po", "INV-0001:chaser:-7"}, drafts={"INV-0001:chaser:-7": ACME_AP}),
    Approve("INV-0001:chaser:-7"),

    # ---- 13 Jan: Beta's PO arrives; the invoice is matched to it ----
    Advance(2),
    Fixture("beta_po"),
    Expect(invoices={"INV-0002": {"po_id": "PO-7781"}},
           pos={"PO-7781": {"remaining": 3_200_000}},
           tasks={"INV-0002:no_po": "done"}, open={"INV-0002:enter"}),

    # ---- 14 Jan: Ariba rejects it ----
    Advance(1),
    Fixture("beta_inv2_rejected"),
    Expect(invoices={"INV-0002": {"portal_status": "rejected"}},
           tasks={"INV-0002:enter": "done"}, open={"INV-0002:rejected:1"}),

    # ---- 18 Jan: no "check the portal" alert while rejected; resubmitted and confirmed ----
    Advance(4),
    Expect(today=date(2027, 1, 18), open={"INV-0002:rejected:1"}, absent=["INV-0002:unconfirmed"]),
    Fixture("beta_inv2_entered"),
    Expect(invoices={"INV-0002": {"portal_status": "entered"}}, tasks={"INV-0002:rejected:1": "done"}, open=set()),

    # ---- 18 Jan: Gamma's PO and first invoice ----
    Fixture("gamma_po"),
    Fixture("gamma_inv3_created"),
    Expect(pos={"PO-3302": {"remaining": 1_800_000}}, open={"INV-0003:enter"}),

    # ---- 19 Jan: Acme is a day overdue; chaser 1 drafted and approved ----
    Advance(1),
    Fixture("gamma_inv3_entered"),
    Expect(open={"INV-0001:chaser:1"}, drafts={"INV-0001:chaser:1": ACME_AP}, sent=[("INV-0001:chaser:-7", ACME_AP)]),
    Approve("INV-0001:chaser:1"),
    Expect(tasks={"INV-0001:chaser:1": "approved"}, open=set(),
           sent=[("INV-0001:chaser:-7", ACME_AP), ("INV-0001:chaser:1", ACME_AP)]),

    # ---- 20-22 Jan: noise, while a new chaser comes each day ----
    Advance(1),
    Fixture("noise_reply"),
    Expect(emails={"CAJ7x9reply0120@mail.acme.example": "ignored"},
           not_parsed=["CAJ7x9reply0120@mail.acme.example"], open={"INV-0001:chaser:2"}),
    Advance(1),
    Fixture("noise_garbled"),
    Expect(emails={GARBLED: "flagged"}, open={f"{GARBLED}:unreadable", "INV-0001:chaser:3"},
           tasks={"INV-0001:chaser:2": "done"}),
    Approve(f"{GARBLED}:unreadable"),
    Expect(tasks={f"{GARBLED}:unreadable": "done"}, open={"INV-0001:chaser:3"}),
    Advance(1),
    Fixture("noise_irrelevant"),
    Expect(emails={"maint-20270123@gamma.coupahost.com": "ignored"}, open={"INV-0001:chaser:4"}),

    # ---- 25 Jan: a week overdue ----
    Advance(3),
    Expect(today=date(2027, 1, 25), open={"INV-0001:chaser:7"}, drafts={"INV-0001:chaser:7": ACME_AP}),
    Approve("INV-0001:chaser:7"),

    # ---- 1 Feb: two weeks overdue; chasers now go to the account owner ----
    Advance(7),
    Expect(today=date(2027, 2, 1), open={"INV-0001:chaser:14"}, drafts={"INV-0001:chaser:14": SAM}),

    # ---- 3 Feb: Acme pays; the unsent chaser closes. Beta's reminder, 7 days before due ----
    Advance(2),
    Fixture("acme_inv1_paid"),
    Expect(invoices={"INV-0001": {"paid_at": "2027-02-03"}},
           tasks={"INV-0001:chaser:16": "done"}, open={"INV-0002:chaser:-7"},
           sent=[("INV-0001:chaser:-7", ACME_AP), ("INV-0001:chaser:1", ACME_AP), ("INV-0001:chaser:7", ACME_AP)]),

    # ---- 10 Feb: Beta pays on time; Gamma's reminder ----
    Advance(7),
    Fixture("beta_inv2_paid"),
    Expect(invoices={"INV-0002": {"paid_at": "2027-02-10"}}, absent=["INV-0002:chaser:1"],
           tasks={"INV-0002:chaser:-7": "done"}, open={"INV-0003:chaser:-7"}),

    # ---- 15 Feb: Gamma's second invoice leaves less than another invoice on the PO ----
    Advance(5),
    Fixture("gamma_inv4_created"),
    Expect(pos={"PO-3302": {"remaining": 600_000}},
           open={"INV-0004:enter", "PO-3302:topup", "INV-0003:chaser:-7"}, drafts={"PO-3302:topup": GAMMA_AP}),
    Approve("PO-3302:topup"),

    # ---- 16 Feb ----
    Advance(1),
    Fixture("gamma_inv4_entered"),
    Fixture("gamma_inv3_paid"),
    Expect(open=set(), absent=["INV-0003:chaser:1"]),

    # ---- 1 Mar: PO-3302 ends in 60 days; Beta's next invoice ----
    Advance(13),
    Expect(today=date(2027, 3, 1), open={"PO-3302:renewal:60"}, drafts={"PO-3302:renewal:60": GAMMA_AP}),
    Approve("PO-3302:renewal:60"),
    Fixture("beta_inv5_created"),
    Expect(invoices={"INV-0005": {"po_id": "PO-7781"}}, open={"INV-0005:enter"}),

    # ---- 4 Mar: no confirmation 3 days after the prompt ----
    Advance(2),
    Expect(open={"INV-0005:enter"}),
    Advance(1),
    Expect(today=date(2027, 3, 4), open={"INV-0005:enter", "INV-0005:unconfirmed"}),

    # ---- 17 Mar: Gamma pays ----
    Advance(13),
    Fixture("gamma_inv4_paid"),

    # ---- 31 Mar: 30 days left; finance dismisses this one ----
    Advance(14),
    Expect(today=date(2027, 3, 31), open={"INV-0005:enter", "INV-0005:unconfirmed", "PO-3302:renewal:30"}),
    Dismiss("PO-3302:renewal:30"),

    # ---- 16 Apr: 14 days left ----
    Advance(16),
    Expect(today=date(2027, 4, 16), open={"INV-0005:enter", "INV-0005:unconfirmed", "PO-3302:renewal:14"}),

    # ---- 23 Apr: 7 days left. INV-0005 is overdue but was never entered, so no chaser ----
    Advance(7),
    Expect(today=date(2027, 4, 23), open={"INV-0005:enter", "INV-0005:unconfirmed", "PO-3302:renewal:7"},
           tasks={"PO-3302:renewal:14": "done"}, absent=["INV-0005:chaser:1", "INV-0005:chaser:2"]),
    Approve("PO-3302:renewal:7"),

    # ---- 3 May: PO-3302 ended on 30 Apr with no replacement, so it's chased daily ----
    Advance(10),
    Expect(today=date(2027, 5, 3),
           open={"INV-0005:enter", "INV-0005:unconfirmed", "PO-3302:renewal:-3"},
           drafts={"PO-3302:renewal:-3": GAMMA_AP},
           tasks={"PO-3302:renewal:30": "dismissed", "PO-3302:renewal:7": "approved",
                  "PO-3302:renewal:3": "done", "PO-3302:renewal:1": "done", "PO-3302:renewal:-1": "done"},
           invoices={"INV-0003": {"paid_at": "2027-02-16"}, "INV-0004": {"paid_at": "2027-03-17"}},
           sent=[("INV-0001:chaser:-7", ACME_AP), ("INV-0001:chaser:1", ACME_AP), ("INV-0001:chaser:7", ACME_AP),
                 ("PO-3302:topup", GAMMA_AP), ("PO-3302:renewal:60", GAMMA_AP), ("PO-3302:renewal:7", GAMMA_AP)]),
]


def test_timeline_events():
    """Standard event JSON and a fake parser. Deterministic."""
    run(STORY, mode="events", parses=json.loads((FIXTURES / "parses.json").read_text()))


@pytest.mark.openai
def test_timeline_raw():
    """Raw Stripe JSON, .eml files and Slack payloads through the real adapters and the OpenAI parser."""
    from tracker.config import load_config
    from tracker.parser import OpenAIParser

    run(STORY, mode="raw", parser=Recording(OpenAIParser(load_config())))
