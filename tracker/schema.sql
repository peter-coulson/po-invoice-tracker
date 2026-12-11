-- The tracker's records. Mirrors tracker/models.py; the store creates these tables.
-- Amounts are integer pence. Dates are ISO text, UK time. json columns hold lists and objects.

create table if not exists customers (
    id              text primary key,  -- Stripe customer id
    name            text not null,
    portal          text not null,     -- coupa | ariba
    portal_senders  json not null,     -- addresses whose emails are read
    billing_contact text not null,
    owner           text not null      -- "Name <email>"; gets chasers from day 14
);

create table if not exists purchase_orders (
    id           text primary key,     -- the PO number
    customer_id  text not null references customers(id),
    po_number    text not null,
    amount       integer not null,     -- remaining = amount - invoices matched to it
    end_date     text not null,
    source_email text                  -- message id of the PO email
);

create table if not exists invoices (
    id            text primary key,    -- the invoice number
    stripe_id     text not null,
    number        text not null,
    customer_id   text not null references customers(id),
    po_number     text,                -- as cited on the Stripe invoice
    po_id         text references purchase_orders(id),  -- as matched
    amount        integer not null,
    issued        text not null,
    due           text not null,
    portal_status text not null,       -- awaiting_entry | entered | rejected
    paid_at       text
);

create table if not exists tasks (
    id          text primary key,      -- e.g. INV-0001:chaser:2, PO-4471:renewal:60
    kind        text not null,         -- enter, no_po, unconfirmed, rejected, unreadable, chaser, renewal, topup
    customer_id text not null references customers(id),
    po_id       text references purchase_orders(id),
    invoice_id  text references invoices(id),
    email_id    text,                  -- message id of the email it came from
    created     text not null,
    state       text not null,         -- open | approved | dismissed | done
    message     text not null,         -- the Slack text
    email       json,                  -- {to, subject, body} for messages to a customer or owner
    note        text,                  -- why it closed
    sent_on     text
);

create table if not exists events (    -- append-only: every input and what came of it
    id          integer primary key,
    source      text not null,         -- stripe | email | slack | clock
    kind        text not null,         -- invoice_created, invoice_paid, email_received, task_approved, ...
    occurred_at text not null,
    payload     json not null,
    raw_ref     text,                  -- Stripe event id or email message id
    parsed      json,                  -- what the parser read, for emails
    outcome     text,                  -- read | flagged | ignored, for emails
    refs        json not null          -- records it touched
);
