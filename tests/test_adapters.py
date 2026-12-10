"""Raw inputs become exactly the standard events the timeline uses."""

import json
from datetime import date

import pytest

from harness import FIXTURES, UK, at
from tracker.adapters import clock_event, email_to_event, slack_to_event, stripe_to_event
from tracker.models import Event

RAW = sorted((FIXTURES / "raw").iterdir())


@pytest.mark.parametrize("path", RAW, ids=lambda p: p.name)
def test_raw_fixture_becomes_its_event(path):
    expected = Event.model_validate_json((FIXTURES / "events" / f"{path.stem}.json").read_text())
    if path.suffix == ".eml":
        got = email_to_event(path.read_bytes())
    else:
        got = stripe_to_event(json.loads(path.read_text()))
    assert got.model_dump() == expected.model_dump()


def test_every_event_fixture_has_a_raw_form():
    assert {p.stem for p in RAW} == {p.stem for p in (FIXTURES / "events").iterdir()}


def test_html_only_email_becomes_text():
    raw = (
        b"From: Coupa <no-reply@acme.coupahost.com>\r\nTo: finance@coloop.example\r\n"
        b"Subject: PO\r\nDate: Mon, 04 Jan 2027 09:30:00 +0000\r\nMessage-ID: <x1@acme.coupahost.com>\r\n"
        b"MIME-Version: 1.0\r\nContent-Type: text/html; charset=utf-8\r\n\r\n"
        b"<html><head><style>p{color:red}</style></head><body><table><tr><td>PO Number</td><td>PO-1</td></tr>"
        b"</table><p>Total: 1,000.00&nbsp;GBP</p></body></html>"
    )
    event = email_to_event(raw)
    body = event.payload["body"]
    assert "PO-1" in body and "1,000.00" in body and "GBP" in body
    assert "<" not in body and "color:red" not in body
    assert event.payload["from"] == "no-reply@acme.coupahost.com"
    assert event.payload["message_id"] == "x1@acme.coupahost.com"


def test_unknown_stripe_event_type_is_rejected():
    with pytest.raises(ValueError):
        stripe_to_event({"id": "evt_1", "type": "customer.created", "created": 1799056800, "data": {"object": {}}})


def test_slack_clicks():
    when = at(date(2027, 1, 19), 11)
    for action, kind in [("approve", "task_approved"), ("dismiss", "task_dismissed")]:
        event = slack_to_event({"type": "block_actions", "user": {"id": "U1"},
                                "actions": [{"action_id": action, "value": "INV-0001:chaser:1",
                                             "action_ts": f"{when.timestamp():.6f}"}]})
        assert (event.source, event.kind, event.payload) == ("slack", kind, {"task_id": "INV-0001:chaser:1"})
        assert event.occurred_at == when


def test_clock_event():
    event = clock_event(date(2027, 3, 28))
    assert (event.source, event.kind, event.payload) == ("clock", "day_passed", {"today": "2027-03-28"})
    assert event.occurred_at.astimezone(UK).date() == date(2027, 3, 28)
