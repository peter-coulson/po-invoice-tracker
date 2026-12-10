# Getting Paid: PO and invoice tracker

Tracks invoices for customers who pay through procurement portals (Coupa, Ariba), from purchase order to payment. It reads portal emails and Stripe events, works out what needs doing, and posts tasks to Slack. A person approves anything that goes to a customer.

Dummy data only.

## How it works

Every input becomes one standard event. The core applies the rules to its records and returns tasks.

```
Stripe ─┐
Email  ─┼─> adapter ─> Event ─> core (rules, records) ─> tasks ─> Slack / email
Slack  ─┤
Clock  ─┘
```

- **Events are handled when they arrive.** That covers Stripe invoices and payments, portal emails, and approvals in Slack.
- **Day-count rules run once a day** in `run_daily(today)`. These are chasers, renewals and missing confirmations.
  - A rule fires when its threshold has passed and its task doesn't exist yet.
  - Running it twice does nothing extra, and a missed day catches up.
- **The parser (OpenAI) turns a portal email into fixed fields with a confidence.** Only emails from a customer's stored portal addresses reach it.
  - Low confidence goes to a person.
  - So does a field that doesn't match a record.

## Events

```json
{"source": "stripe | email | slack | clock", "kind": "...", "occurred_at": "2026-12-10T09:00:00Z", "payload": {}}
```

| kind | payload |
|---|---|
| `invoice_created` | `stripe_id`, `number`, `customer_id`, `amount`, `issued`, `due`, `po_number` |
| `invoice_paid` | `stripe_id`, `paid_at` |
| `email_received` | `message_id`, `from`, `subject`, `body` |
| `task_approved` | `task_id` |
| `task_dismissed` | `task_id` |
| `day_passed` | `today` |

Tests, the demo and real adapters all produce exactly these.

## Invariants

1. A person approves every message to a customer. Approval re-checks the record, so a chaser for an invoice that has since been paid is closed, not sent.
2. The parser only reads. Rules decide timing and matching; templates decide wording.
3. Anything that doesn't match cleanly goes to a person. Nothing is dropped silently.
4. The core takes the date as input and does no I/O.
5. Every input enters as an event, including the demo's.

## Running

```sh
uv sync
uv run pytest                 # deterministic tests, fake parser, no network
uv run python -m tracker.demo # demo at http://localhost:8000
```

Parser eval. This calls OpenAI and needs `OPENAI_API_KEY`:

```sh
uv run python -m tracker.eval
```

## Tests

- **Scenarios.** Each scenario is a sequence of events with an expected end state: records, tasks and messages. They cover the full flow from PO to payment and every exception path.
  - They use a fake parser, so they are fast and repeatable.
  - The demo script is one of them.
- **Parser eval.** Invented portal emails, including garbled and ambiguous ones, each with expected fields. The eval reports a score.
  - Run it on demand, since it costs API calls and results vary between runs.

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
- One PO per invoice. No partial payments, credit notes or disputes.
- Calendar days, UK time.
- Stripe is the record of payment. There is no bank reconciliation.
- No retries. There is one Slack channel with no backup owners.
