"""The demo starts, and clicking through it reproduces the start of the Acme story.

Clicks are the same HTTP calls the page's buttons make.
"""

import json
import re
import threading
import urllib.request
from datetime import date, datetime

import pytest

from tracker.demo import make_server
from tracker.models import EmailIn, Parsed

MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def regex_parser(email: EmailIn) -> Parsed:
    """A crude stand-in for the OpenAI parser, enough for the demo's own emails."""
    text = email.subject + "\n" + email.body
    po = re.search(r"PO-\d+", text)
    inv = re.search(r"INV-\d+", text)
    amt = re.search(r"(?:£|GBP)\s?([\d,]+(?:\.\d\d)?)", text)
    end = re.search(r"(?:until|ends?|end date)[:\s]+(\d{1,2}) (\w{3})\w* (\d{4})", text, re.I)
    reason = re.search(r"Reason:\s*(.+)", text)
    fields = dict(po_number=po and po[0], invoice_number=inv and inv[0], amount=None, end_date=None,
                  rejection_reason=None, confidence=0.95)
    if inv and re.search(r"reject", text, re.I):
        return Parsed(kind="invoice_rejected", **fields | {"rejection_reason": reason and reason[1].strip()})
    if inv and re.search(r"submitted|sent to", text, re.I):
        return Parsed(kind="invoice_entered", **fields)
    if po and amt and end:
        d = date(int(end[3]), MONTHS.index(end[2][:3].title()) + 1, int(end[1]))
        return Parsed(kind="po_created", **fields | {"amount": float(amt[1].replace(",", "")), "end_date": d})
    return Parsed(kind="other", **fields | {"confidence": 0.3})


class Demo:
    def __init__(self, parser):
        self.server = make_server(port=0, parser=parser)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = "http://127.0.0.1:%d" % self.server.server_address[1]

    def get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=60) as r:
            return r.status, r.read().decode()

    def click(self, action, **body):
        req = urllib.request.Request(self.base + "/api/" + action, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read())

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def acme(state):
    open_ = {t["id"] for t in state["tasks"] if t["state"] == "open" and t["customer_id"] == "cus_acme"}
    invoices = {i["id"]: i for i in state["invoices"] if i["customer_id"] == "cus_acme"}
    return open_, invoices


def acme_story(demo: Demo):
    status, html = demo.get("/")
    assert status == 200 and "Getting Paid" in html

    s = demo.click("reset")
    assert s["today"] == "2027-01-04" and not s["invoices"] and len(s["customers"]) == 3

    # Mon 4 Jan: Acme issues a PO; finance invoices against it.
    s = demo.click("issue_po", customer_id="cus_acme", amount=50000, end_days=361)
    assert [p["id"] for p in s["pos"]] == ["PO-4471"]
    s = demo.click("create_invoice", customer_id="cus_acme", amount=20000, due_days=14, po_number="PO-4471")
    open_, invs = acme(s)
    assert invs["INV-0001"]["po_id"] == "PO-4471" and invs["INV-0001"]["portal_status"] == "awaiting_entry"
    assert open_ == {"INV-0001:enter"}

    # 5 Jan: finance enters it in Coupa; Coupa confirms by email.
    s = demo.click("advance", days=1)
    s = demo.click("enter", invoice_id="INV-0001")
    open_, invs = acme(s)
    assert invs["INV-0001"]["portal_status"] == "entered" and open_ == set()

    # 19 Jan: a day overdue.
    s = demo.click("advance", days=14)
    assert s["today"] == "2027-01-19"
    open_, _ = acme(s)
    assert open_ == {"INV-0001:chaser:1"}
    s = demo.click("approve", task_id="INV-0001:chaser:1")
    assert [(m["task_id"], m["to"]) for m in s["sent"]] == [("INV-0001:chaser:1", "ap@acme.example")]

    # A reply from a person at Acme is ignored, unparsed.
    s = demo.click("send_email", sender="jane.doe@acme.example", subject="Re: Invoice INV-0001",
                   body="Thanks, should be paid on the next run.")
    assert s["emails"][-1]["outcome"] == "ignored" and s["emails"][-1]["parsed"] is None

    # Acme pays.
    s = demo.click("pay", invoice_id="INV-0001")
    _, invs = acme(s)
    assert invs["INV-0001"]["paid_at"] == "2027-01-19"

    # Load example replays the start of the story.
    s = demo.click("example")
    open_, invs = acme(s)
    assert s["today"] == "2027-01-19"
    assert invs["INV-0001"]["portal_status"] == "entered" and invs["INV-0001"]["paid_at"] is None
    assert open_ == {"INV-0001:chaser:1"}


def test_demo_acme_story():
    demo = Demo(regex_parser)
    try:
        acme_story(demo)
    finally:
        demo.close()


def test_demo_rejection_and_unknown_sender():
    demo = Demo(regex_parser)
    try:
        demo.click("reset")
        demo.click("issue_po", customer_id="cus_acme", amount=50000, end_days=361)
        demo.click("create_invoice", customer_id="cus_acme", amount=20000, due_days=14, po_number="PO-4471")
        s = demo.click("reject", invoice_id="INV-0001", reason="Tax code missing")
        open_, invs = acme(s)
        assert invs["INV-0001"]["portal_status"] == "rejected" and open_ == {"INV-0001:rejected:1"}
        # The portal moves address: its emails are now ignored.
        s = demo.click("enter", invoice_id="INV-0001", sender="no-reply@acme-new.coupahost.com")
        assert s["emails"][-1]["outcome"] == "ignored"
        open_, _ = acme(s)
        assert open_ == {"INV-0001:rejected:1"}
    finally:
        demo.close()


@pytest.mark.openai
def test_demo_acme_story_with_openai():
    from tracker.config import load_config
    from tracker.parser import OpenAIParser

    demo = Demo(OpenAIParser(load_config()))
    try:
        acme_story(demo)
    finally:
        demo.close()
