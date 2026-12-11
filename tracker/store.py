"""SQLite mirror of the records. Tables are in schema.sql, one column per model field."""

import json
import sqlite3
from pathlib import Path

from tracker.models import Customer, Event, Invoice, PurchaseOrder, State, Task

SCHEMA = Path(__file__).with_name("schema.sql")
TABLES = {  # table -> (State field, model)
    "customers": ("customers", Customer),
    "purchase_orders": ("pos", PurchaseOrder),
    "invoices": ("invoices", Invoice),
    "tasks": ("tasks", Task),
    "events": ("events", Event),
}


class Store:
    def __init__(self, path: str = ":memory:"):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.executescript(SCHEMA.read_text())
        self.json = {t: {c[1] for c in self.db.execute(f"pragma table_info({t})") if c[2] == "json"} for t in TABLES}

    def load(self) -> State:
        data = {}
        for table, (field, model) in TABLES.items():
            cols = list(model.model_fields)
            rows = sorted(self.db.execute(f"select rowid, {', '.join(cols)} from {table}"))
            data[field] = [model.model_validate({c: json.loads(v) if c in self.json[table] and v is not None else v
                                                 for c, v in zip(cols, row[1:])}) for row in rows]
        return State(**data)

    def save(self, state: State):
        with self.db:
            for table, (field, model) in TABLES.items():
                cols = list(model.model_fields)
                self.db.execute(f"delete from {table}")
                rows = [[json.dumps(v) if c in self.json[table] and v is not None else v
                         for c, v in ((c, r.model_dump(mode="json")[c]) for c in cols)] for r in getattr(state, field)]
                self.db.executemany(f"insert into {table} values({', '.join('?' * len(cols))})", rows)
