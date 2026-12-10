"""SQLite mirror of the records: one table per model, one column per field, values as JSON."""

import json
import sqlite3

from tracker.models import Customer, Event, Invoice, PurchaseOrder, State, Task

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
        existing = {r[0] for r in self.db.execute("select name from sqlite_master")}
        for table, (_, model) in TABLES.items():
            if table not in existing:
                cols = ", ".join(f"{c} primary key" if c == "id" else c for c in model.model_fields)
                self.db.execute(f"create table {table} ({cols})")
        self.db.commit()

    def load(self) -> State:
        data = {}
        for table, (field, model) in TABLES.items():
            cols = list(model.model_fields)
            rows = sorted(self.db.execute(f"select rowid, {', '.join(cols)} from {table}"))
            data[field] = [model.model_validate({c: json.loads(v) for c, v in zip(cols, row[1:])}) for row in rows]
        return State(**data)

    def save(self, state: State):
        with self.db:
            for table, (field, model) in TABLES.items():
                cols = list(model.model_fields)
                self.db.execute(f"delete from {table}")
                rows = [[json.dumps(r.model_dump(mode="json")[c]) for c in cols] for r in getattr(state, field)]
                self.db.executemany(f"insert into {table} values({', '.join('?' * len(cols))})", rows)
