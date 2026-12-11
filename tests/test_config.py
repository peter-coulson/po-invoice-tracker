"""Numbers live in settings.toml and wording in templates, and both are wired in."""

import json
from datetime import date

from harness import FIXTURES, Advance, Expect, Fixture, run
from tracker.config import load_config
from tracker.core import render

STORY_START = [Fixture("acme_po"), Fixture("acme_inv1_created"), Advance(1), Fixture("acme_inv1_entered")]
PARSES = json.loads((FIXTURES / "parses.json").read_text())


def test_settings_values():
    s = load_config().settings
    assert s.chaser_days == [-7, 1]
    assert s.chaser_owner_days == 14
    assert s.renewal_days == [60, 30, 14, 7, 3, 1]
    assert s.confirm_days == 3
    assert 0 < s.confidence_threshold < 1
    assert s.openai_model and s.slack_channel.startswith("#") and "@" in s.finance_address
    assert s.timezone == "Europe/London"


def test_changing_chaser_days_in_settings_changes_behaviour():
    cfg = load_config()
    cfg = cfg.model_copy(update={"settings": cfg.settings.model_copy(update={"chaser_days": [2, 9], "chaser_owner_days": 9})})
    run(STORY_START + [
        Advance(14),  # 19 Jan, one day after due: nothing with these settings
        Expect(today=date(2027, 1, 19), open=set()),
        Advance(1),
        Expect(open={"INV-0001:chaser:2"}, drafts={"INV-0001:chaser:2": "ap@acme.example"}),
        Advance(7),
        Expect(open={"INV-0001:chaser:9"}, drafts={"INV-0001:chaser:9": "sam.lee@coloop.example"}),
    ], parses=PARSES, config=cfg)


def test_changing_confirmation_days_changes_behaviour():
    cfg = load_config()
    cfg = cfg.model_copy(update={"settings": cfg.settings.model_copy(update={"confirm_days": 1})})
    run([Fixture("acme_po"), Fixture("acme_inv1_created"), Advance(1),
         Expect(open={"INV-0001:enter", "INV-0001:unconfirmed"})], parses=PARSES, config=cfg)


def test_changing_a_template_changes_the_message():
    cfg = load_config()
    templates = cfg.templates | {"slack_enter": "ENTER {invoice_number} IN {portal} AGAINST {po_number}"}
    tracker, _ = run([Fixture("acme_po"), Fixture("acme_inv1_created")], parses=PARSES,
                     config=cfg.model_copy(update={"templates": templates}))
    assert tracker.state.task("INV-0001:enter").message == "ENTER INV-0001 IN Coupa AGAINST PO-4471"


def test_render_fills_placeholders():
    assert render("Invoice {invoice_number} for {amount} was due {due}.",
                  {"invoice_number": "INV-0001", "amount": "£20,000", "due": "18 Jan 2027"}) \
        == "Invoice INV-0001 for £20,000 was due 18 Jan 2027."


def test_customer_email_text():
    """The approved chaser's email, from the real templates, with fixed inputs."""
    tracker, _ = run(STORY_START + [Advance(14)], parses=PARSES)
    draft = tracker.state.task("INV-0001:chaser:1").email
    assert draft.to == "ap@acme.example"
    text = draft.subject + "\n" + draft.body
    for part in ["INV-0001", "£20,000", "PO-4471", "18 Jan 2027", "Acme Corp"]:
        assert part in text, part
    assert "{" not in text and "}" not in text


def test_every_template_renders_from_a_full_story():
    """Run the whole timeline; no message may contain an unfilled placeholder."""
    from test_timeline import STORY

    tracker, _ = run(STORY, parses=PARSES)
    for task in tracker.state.tasks:
        texts = [task.message] + ([task.email.subject, task.email.body] if task.email else [])
        for text in texts:
            assert text.strip() and "{" not in text, (task.id, text)
