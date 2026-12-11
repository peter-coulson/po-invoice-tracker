# Getting Paid: PO and invoice tracker

Tracks invoices for customers who pay through procurement portals (Coupa, Ariba), from purchase order to payment. It reads portal emails and Stripe events, works out what needs doing, and posts tasks to Slack. A person approves anything that goes to a customer.

Dummy data only.

## Stack

- Python 3.12, managed with `uv`.
- pydantic for every record, event and parser output.
- SQLite (standard library `sqlite3`) for records.
- OpenAI (`gpt-6-luna`, structured outputs) for the email parser only.
- The demo: standard library `http.server` and one plain HTML page. No framework.
- pytest.

## Structure

```
tracker/            the system
  core.py           the rules; pure, takes the date as input, returns effects
  models.py         records, events and effects (pydantic); amounts in pence
  app.py            Tracker: loads records, runs the core, carries out effects
  store.py          saves records to SQLite
  schema.sql        the database tables
  adapters.py       raw Stripe JSON, .eml and Slack payloads to events; mock Slack and mailer
  parser.py         OpenAI email parser
config/             everything that isn't code
  settings.toml     every number: day counts, confidence threshold, model
  templates/        every customer email and Slack message, one file each
  prompts/          the parser's instructions
demo/               a local web page that plays Stripe, the portals, Slack and the clock
  server.py         builds raw inputs and sends them through the adapters
  index.html        the page
  customers.json    three demo customers
  emails/           the portal emails it fakes
tests/, evals/      written first; a checksum test catches any edit
```

## Records

SQLite, five tables: `customers`, `purchase_orders`, `invoices`, `tasks`, and `events` (append-only: every input and what came of it). [`tracker/schema.sql`](tracker/schema.sql) has every column; it mirrors `tracker/models.py`.

PO remaining is derived: amount minus the invoices matched to it. The service loads all records, runs the core and saves them, which is enough at this scale. The tests and the demo use an in-memory database.

## Running

```sh
uv sync
uv run pytest                 # deterministic, fake parser, no network
uv run pytest --openai        # also the eval, the raw-input timeline and the demo with OpenAI
uv run python -m evals.run    # parser eval report
uv run python -m demo.server  # demo at http://localhost:8000
```

The parser, the eval and the demo need `OPENAI_API_KEY`, in the environment or in `.env`.

## How it works

Every input becomes one standard event. The core applies the rules to its records and returns effects: Slack posts, Slack updates and approved emails.

```
Stripe ─┐
Email  ─┼─> adapter ─> Event ─> core (rules, records) ─> effects ─> Slack / email
Slack  ─┤
Clock  ─┘
```

- **Events are handled when they arrive.** That covers Stripe invoices and payments, portal emails, and approvals in Slack.
- **Day-count rules run once a day** in `run_daily(today)`. These are chasers, renewals and missing confirmations.
  - A rule fires when its threshold has passed and its task doesn't exist yet.
  - Running it twice does nothing extra. A missed day catches up, but only the latest step in a series fires, so a missed week sends one chaser, not seven.
- **The parser (OpenAI) turns a portal email into fixed fields with a confidence.** Only emails from a customer's stored portal addresses reach it.
  - Low confidence goes to a person, and so does a garbled email.
  - So does a field that doesn't match a record: an unknown invoice, a PO already recorded, or a PO email missing its amount or end date.

## Rules

| Trigger | Task |
|---|---|
| Stripe invoice cites a live PO (same customer, in date, enough left) | Slack: enter it in the portal against that PO |
| Stripe invoice with no PO number, an unknown, expired or used-up PO | Slack: ask the customer for a PO |
| A PO arrives for a customer with unmatched invoices | Matches those that cite no PO, or this PO, if it covers them |
| No portal confirmation 3 days after the prompt | Slack: check the portal |
| Portal rejection email | Slack: fix and resubmit, with the reason |
| PO has less left than the invoice just billed | Draft: top-up request |
| PO ends within 60, 30, 14, 7, 3 or 1 days | Draft: renewal request |
| PO has ended with no newer PO | Draft: renewal request, daily until a new PO arrives |
| Invoice entered in the portal and due in 7 days | Draft: reminder to check it's approved |
| Invoice entered in the portal and unpaid after due | Draft: chaser, daily from day 1 until paid; from day 14 to the account owner |
| Payment in Stripe | The invoice's open tasks close |

Drafts go out only when approved in Slack. Approval re-checks the record first: a chaser for an invoice paid since, or a renewal or top-up for a PO since replaced, closes without sending. A dismissed task is never recreated, but the next day's chaser or renewal request still comes. Each new one replaces the open one before it, so Slack holds one per invoice or PO.

Chasers only go for invoices the portal has confirmed. An unconfirmed invoice gets the "check the portal" alert instead.

## Events

```json
{"source": "stripe | email | slack | clock", "kind": "...", "occurred_at": "2027-01-04T09:00:00+00:00", "payload": {}}
```

| kind | payload |
|---|---|
| `invoice_created` | `stripe_id`, `number`, `customer_id`, `amount` (pence), `issued`, `due`, `po_number` |
| `invoice_paid` | `stripe_id`, `paid_at` |
| `email_received` | `message_id`, `from`, `subject`, `body` |
| `task_approved` | `task_id` |
| `task_dismissed` | `task_id` |
| `day_passed` | `today` |

Tests, the demo and the adapters all produce exactly these. The service turns `occurred_at` into a UK date and passes it to the core.

## Invariants

1. A person approves every message to a customer. Approval re-checks the record, so a chaser for an invoice that has since been paid is closed, not sent.
2. The parser only reads. Rules decide timing and matching; templates decide wording.
3. Anything that doesn't match cleanly goes to a person. Nothing is dropped silently.
4. The core takes the date as input and does no I/O.
5. Every input enters as an event, including the demo's.

## Tests

- **Timeline.** Three customers over four months, written as a story of events, day advances and checkpoints. It covers PO to payment, chasers to the account owner, a missing PO, a rejection, a missing confirmation, top-up and renewals, and noise.
  - It runs twice: standard event JSON with a fake parser (deterministic), and raw Stripe JSON, `.eml` files and Slack payloads through the real adapters and the OpenAI parser.
- **Scenarios.** Exception paths in the same format: paid before approval, a skipped week, a dismissed task, expired and used-up POs, another customer's PO, unknown invoices, incomplete PO emails, a replaced PO, a repeated Stripe event.
- **Structure.** The core imports no I/O and never reads the clock; no day counts in the core or customer-facing text in code; the service only takes events; the demo goes through the adapters.
- **Config.** Changing a setting or a template changes behaviour.
- **Demo.** Scripted clicks over HTTP reproduce the start of the Acme story.
- **Parser eval.** 15 invented portal emails (Coupa and Ariba styles, mixed date and amount formats, forwarded, HTML-only, truncated, garbled, irrelevant), each with expected fields. Pass bar: at least 90% right and zero confident misreads. A misread is any wrong field at or above the confidence threshold.

## Demo vs production

| Demo | Production |
|---|---|
| Stripe, email and Slack are simulated | Stripe webhook, a mailbox push notification for each new email, and a Slack app. The events are the same, so only the adapters change. |
| Clock buttons run the daily check | A scheduled job, with an alert if it doesn't run |
| Parser tested on invented emails | Measured on real portal emails first; data terms agreed with OpenAI |
| Customers pre-loaded | Each customer's portal sender address and PO recorded at account setup |

## Out of scope

Chosen to keep the build to one afternoon. Each could be added without changing the core design.

- Human replies are not read. Reading "paying Friday" to pause chasers would be the first addition.
- Emails from unknown senders are ignored, not flagged.
- Finance enters invoices into portals by hand, because portals vary and a wrong submission is costly.
- One PO per invoice. No partial payments, credit notes, disputes or PO change orders (a second email about a recorded PO goes to a person).
- Calendar days, UK time.
- Stripe is the record of payment. There is no bank reconciliation.
- No retries. There is one Slack channel with no backup owners.
