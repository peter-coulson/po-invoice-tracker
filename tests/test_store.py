"""Records survive a restart: SQLite mirrors the pydantic models."""

import json

from harness import FIXTURES, Advance, Approve, Fixture, FakeParser, customers, run
from tracker.app import Tracker

STEPS = [Fixture("acme_po"), Fixture("acme_inv1_created"), Advance(1), Fixture("acme_inv1_entered"),
         Advance(14), Approve("INV-0001:chaser:1")]


def test_state_reloads_from_sqlite(tmp_path, monkeypatch):
    db = tmp_path / "tracker.db"
    parses = json.loads((FIXTURES / "parses.json").read_text())
    import harness

    real = harness.Tracker
    monkeypatch.setattr(harness, "Tracker", lambda **kw: real(**kw | {"db_path": str(db)}))
    first, _ = run(STEPS, parses=parses)
    again = Tracker(customers=customers(), parser=FakeParser({}), db_path=str(db))
    assert again.state.model_dump() == first.state.model_dump()
    assert again.state.task("INV-0001:chaser:1").state == "approved"
    assert len(again.state.customers) == 3
