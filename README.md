# Wallet-based per-minute session billing

A Django + Django REST Framework backend for paid 1:1 consultations. Users keep a prepaid wallet, book a provider, and pay per minute while the session runs. When the wallet can't cover the next minute, the system ends the session.

Contents: [Setup](#setup) · [Tests](#tests) · [API](#api) · [State diagram](#state-diagram) · [ER diagram](#er-diagram) · [Implementation decisions](#implementation-decisions) · [Scaling](#scaling) · [Demo UI](#demo-ui) · [Deploy on Render](#deploy-on-render) · [AI usage](#ai-usage)

## Setup

Requires Python 3.10 or newer.

**Quick start with [Task](https://taskfile.dev):** run `task` in the repo. It creates `.venv`, installs the requirements, migrates, seeds the demo accounts and serves the console at http://127.0.0.1:8000/ with 10-second billing minutes.

| Command | What it does |
|---|---|
| `task` or `task start` | Install whatever is missing, then run the server. `task start MINUTE=60 PORT=8001` uses real minutes on another port |
| `task install` | Create `.venv`, install requirements, migrate and seed |
| `task test` | Run the test suite |
| `task reset` | Wipe all data and re-seed the demo accounts |

Without Task:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
python manage.py seed_demo
python manage.py runserver
```

`seed_demo` creates the users asha and ravi and the providers dr_rao (Rs 50/min) and meera (Rs 20/min).

Open http://127.0.0.1:8000/ for the demo console, or call the API under `/api/`. All demo accounts use the password `demo-pass-123`, and `seed_demo` prints an API token for each one.

To watch a whole session play out without waiting real minutes, shorten the billing minute:

```bash
BILLING_MINUTE_SECONDS=10 python manage.py runserver
```

**PostgreSQL.** SQLite is the default. Set `POSTGRES_DB` to switch to PostgreSQL. `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_HOST` and `POSTGRES_PORT` are also read, with defaults of `postgres`, empty, `localhost` and `5432`.

```bash
POSTGRES_DB=billing POSTGRES_USER=me POSTGRES_PASSWORD=secret python manage.py migrate
```

**Billing runs.** Billing is triggered by `POST /api/sessions/{id}/bill/`, or for every running session at once by `bill_sessions`. Without options it makes one pass. With `--every 5` it keeps billing every 5 seconds until stopped.

```bash
python manage.py bill_sessions
python manage.py bill_sessions --every 5
```

| Setting | Default | Meaning |
|---|---|---|
| `BILLING_MINUTE_SECONDS` | `60` | Length of one billable minute |
| `RECHARGE_WEBHOOK_SECRET` | `dev-webhook-secret` | Shared secret the mock gateway sends in `X-Webhook-Secret` |
| `DEMO_MODE` | on with debug, off without | Lets the demo page send the gateway callback itself, which puts the webhook secret in the page. Play money only |
| `DJANGO_SECRET_KEY`, `DJANGO_DEBUG`, `DJANGO_ALLOWED_HOSTS` | dev values | Standard Django settings |

With `DJANGO_DEBUG=0` the app refuses to start until `DJANGO_SECRET_KEY` and `RECHARGE_WEBHOOK_SECRET` are set.

## Tests

```bash
python manage.py test
```

There are 55 tests. Three of them run threads against each other: 8 billing runs for the same minute, 8 copies of the same callback, and an "end" that arrives during a billing run. They are there to check the row locks, which SQLite doesn't have, so they run only on PostgreSQL. I ran the whole suite on both databases.

The six required scenarios are in `consultations/tests.py`, class `RequiredScenarios`:

| Required scenario | Test |
|---|---|
| 1. Insufficient balance: less than 5 minutes' worth can't start | `test_1_insufficient_balance_blocks_start` |
| 2. Happy path: recharge → create → accept → start → 2 billed minutes → end | `test_2_happy_path` |
| 3. Balance runs out: auto-ends, never negative, reason recorded | `test_3_balance_runs_out` |
| 4. Invalid transition (end before start) returns 400 | `test_4_invalid_transition_returns_400` |
| 5. Duplicate recharge callback credits once | `test_5_duplicate_recharge_callback_credits_once` |
| 6. Duplicate billing for the same minute charges once | `test_6_duplicate_billing_charges_once` |

Other tests cover every action from every state that forbids it, role checks (403) and visibility (404), the provider declining and the user reassigning, the rate staying fixed after start, catch-up after missed billing runs, fractional rates, one broken session not stopping the billing run, settling the started minute on end, the database constraints themselves, the wallet ledger adding up to the balance, webhook authentication, conflicting callbacks, input validation, the `bill_sessions` command, and a query-count check that fails if the session list turns into N+1 queries.

Tests control time by patching `django.utils.timezone.now`, so a 5-minute session takes milliseconds.

## API

Auth is DRF token auth: send `Authorization: Token <key>`. You get a key from register, login or `seed_demo`.

| Method and path | Who | What it does |
|---|---|---|
| `POST /api/auth/register/` | anyone | `{username, password, role: USER\|PROVIDER, rate_per_minute?}`. Providers must set a rate. Returns `{token, user}`. |
| `POST /api/auth/login/` | anyone | `{username, password}`. Returns `{token, user}`. |
| `GET /api/auth/me/` | any | The current user. |
| `PATCH /api/auth/me/` | PROVIDER | `{rate_per_minute}`. Changes the rate for sessions that start later. A running session keeps the rate it started with. |
| `GET /api/providers/` | anyone | Providers with their rate and the minimum balance needed to start (5 × rate). Public, like a directory. |
| `GET /api/wallet/` | any | `{balance}` |
| `GET /api/wallet/recharges/` | any | My recharges. |
| `POST /api/wallet/recharges/` | any | `{amount}` (1 to 100000, 2 decimal places). Creates a `pending` recharge with a unique `reference`. |
| `GET /api/wallet/transactions/` | any | My wallet ledger, newest first: every credit and debit with `kind`, signed `amount`, `balance_after` and `reference`. The balance always equals the sum of the amounts. |
| `POST /api/wallet/recharges/callback/` | gateway | `{reference, status: success\|failed}` plus the `X-Webhook-Secret` header. Idempotent. Returns the recharge and `credited: true\|false`. |
| `GET /api/sessions/`, `GET /api/sessions/{id}/` | participants | Sessions where I'm the user or the provider, with the event timeline and per-minute charges. |
| `POST /api/sessions/` | USER | `{provider?}`. Creates a session. With a provider it is assigned in the same call. |
| `POST /api/sessions/{id}/assign/` | its user | `{provider}`. `unassigned → assigned` |
| `POST /api/sessions/{id}/accept/` | its provider | `assigned → accepted_by_provider` |
| `POST /api/sessions/{id}/decline/` | its provider | `assigned → unassigned`, so the user can pick someone else |
| `POST /api/sessions/{id}/start/` | its user | `accepted_by_provider → in_progress`. Checks the balance, locks the rate and charges minute 1. |
| `POST /api/sessions/{id}/end/` | its user or provider | Settles any started minute, then `in_progress → completed`. |
| `POST /api/sessions/{id}/cancel/` | its user or provider | `cancelled`. Only before the session starts. |
| `POST /api/sessions/{id}/bill/` | its user or provider | The billing operation. Safe to call any number of times. |

Errors follow the usual DRF shapes. Business-rule failures are always HTTP 400 and carry a stable code:

```json
{"code": "invalid_transition", "detail": "Can't end a session that is 'accepted_by_provider'. Allowed next states: cancelled, in_progress."}
```

The codes are `invalid_transition`, `insufficient_balance`, `session_already_in_progress` and `recharge_already_final`. Acting on a session in the wrong role returns 403. A session you're not part of returns 404.

A session in the API looks like this (trimmed):

```json
{
  "id": 1, "user": "asha", "provider": "dr_rao", "status": "completed",
  "rate_per_minute": "50.00", "billed_minutes": 5, "amount_billed": "250.00", "talk_seconds": 301,
  "ended_by": "system", "end_reason": "insufficient_balance", "end_reason_display": "Insufficient balance",
  "started_at": "...", "ended_at": "...",
  "events": [{"from_status": "in_progress", "to_status": "completed", "actor": "system", "note": "Insufficient balance", "at": "..."}],
  "charges": [{"minute": 1, "amount": "50.00", "charged_at": "..."}]
}
```

## State diagram

```mermaid
stateDiagram-v2
    [*] --> unassigned: user creates
    unassigned --> assigned: assign (user)
    assigned --> unassigned: decline (provider)
    assigned --> accepted_by_provider: accept (provider)
    accepted_by_provider --> in_progress: start (user) needs 5x rate, locks rate, charges minute 1
    in_progress --> completed: end (user or provider)
    in_progress --> completed: system, wallet can't cover the next minute
    unassigned --> cancelled: cancel
    assigned --> cancelled: cancel
    accepted_by_provider --> cancelled: cancel
    completed --> [*]
    cancelled --> [*]
```

The whole machine is the `TRANSITIONS` table on `ConsultationSession` in `consultations/models.py`. Any move not listed there is rejected with a 400.

## ER diagram

```mermaid
erDiagram
    USER ||--|| WALLET : owns
    WALLET ||--o{ WALLET_TRANSACTION : "one row per balance change"
    USER ||--o{ RECHARGE : initiates
    USER ||--o{ CONSULTATION_SESSION : "books (user)"
    USER |o--o{ CONSULTATION_SESSION : "serves (provider)"
    CONSULTATION_SESSION ||--o{ SESSION_CHARGE : "one row per billed minute"
    CONSULTATION_SESSION ||--o{ SESSION_EVENT : "one row per state change"

    USER {
        bigint id PK
        string username UK
        string role "USER or PROVIDER"
        decimal rate_per_minute "providers only, CHECK > 0"
    }
    WALLET {
        bigint id PK
        bigint user_id FK "unique"
        decimal balance "CHECK >= 0"
    }
    WALLET_TRANSACTION {
        bigint id PK
        bigint wallet_id FK "INDEX(wallet, created_at)"
        string kind "recharge or session_charge"
        decimal amount "+ credit, - debit; sign CHECKed against kind"
        decimal balance_after "CHECK >= 0"
        string reference UK "rch_... or session-ID-minute-N"
        datetime created_at
    }
    RECHARGE {
        bigint id PK
        bigint user_id FK
        decimal amount "CHECK > 0"
        string reference UK
        string status "pending, success, failed"
        int callback_count
        datetime created_at
        datetime completed_at
    }
    CONSULTATION_SESSION {
        bigint id PK
        bigint user_id FK
        bigint provider_id FK "nullable"
        string status "partial UNIQUE(user) where in_progress"
        decimal rate_per_minute "copied at start"
        int billed_minutes
        decimal amount_billed
        int talk_seconds
        string ended_by "user, provider, system"
        string end_reason
        datetime started_at
        datetime ended_at
    }
    SESSION_CHARGE {
        bigint id PK
        bigint session_id FK
        int minute "UNIQUE(session, minute)"
        decimal amount
        datetime charged_at
    }
    SESSION_EVENT {
        bigint id PK
        bigint session_id FK
        string from_status
        string to_status
        string actor
        string note
        datetime at
    }
```

## Implementation decisions

**Rules live in service functions, not in views.** `consultations/services.py` and `wallet/services.py` hold every state change and every money movement. Views only parse the request and call a service, so the API, the `bill_sessions` command and the tests all go through the same code.

**The state machine is a table.** `ConsultationSession.TRANSITIONS` maps each status to the statuses it may move to. One method, `check_transition`, enforces it and raises a 400 that names the current state and the allowed next states. Every move writes a `SessionEvent` row, so each session keeps an audit trail of who did what and when. Role checks run before state checks: the wrong role gets 403, and a stranger gets 404 because sessions are filtered to their participants.

**Billing is prepaid, per started minute.** Minute 1 is charged when the session starts. After that, minute N is charged as soon as it begins: the minutes due are `max(1, ceil(elapsed / 60))`. I chose this over billing finished minutes because "the wallet can't cover the next minute" then becomes one check at the moment that minute starts. If it fails, the session ends right there, so unpaid talk is limited to the gap between two billing runs. The cost is that a partial minute counts as a full one: Rs 50/min for exactly 3:00 is Rs 150, as in the brief, and 3:20 is Rs 200. That matches how per-minute consultation apps usually bill.

**The wallet can't go negative.** A debit is a single conditional UPDATE: `SET balance = balance - x WHERE balance >= x`. If it changes no row, the debit didn't happen, and two concurrent debits can't both pass the check. A `CHECK (balance >= 0)` constraint on the table backs this up.

**A minute can't be charged twice.** Four things prevent it:

1. Every billing path locks the session row (`SELECT ... FOR UPDATE`), so billing, start and end for one session never interleave.
2. `billed_minutes` is a high-water mark: billing only charges minutes above it.
3. `SessionCharge` has `UNIQUE(session, minute)`.
4. The ledger row for the debit has the unique reference `session-<id>-minute-<n>`.

If anything got past the first two, an insert fails and the whole transaction, debit included, rolls back.

The Postgres-only concurrency test fires 8 threads at the same minute and checks that exactly one charge lands.

**Recharge callbacks are idempotent through compare-and-set.** The callback runs `UPDATE recharge SET status = 'success' WHERE reference = ? AND status = 'pending'`. Only the call that actually changes the row credits the wallet, so repeated or concurrent "success" callbacks credit once. The ledger backs this up: its row for a recharge uses the recharge's reference, which is unique. A repeat of the same final status returns 200 with `credited: false`, so a real gateway would stop retrying. A conflicting one, such as `success` after `failed`, returns 400. `callback_count` counts the accepted callbacks, repeats included. A rejected, conflicting one rolls back and isn't counted. The webhook is authenticated with a shared secret header, compared in constant time.

**Insufficient balance.** Starting needs `5 × rate`, checked against the provider's current rate. That rate is then copied onto the session and never read from the provider again, so later rate changes don't touch a running session. When billing finds it can't pay the next minute, the session moves to `completed` with `ended_by = system` and `end_reason = insufficient_balance`. It stores `talk_seconds` (actual time from start to end) next to `billed_minutes` and `amount_billed`. The wallet keeps whatever it couldn't spend: Rs 40 in the brief's example.

**One running session per user.** `start` checks for another `in_progress` session before it checks the balance, because topping up wouldn't help. A partial unique index (`UNIQUE(user) WHERE status = 'in_progress'`) backs that check up if two start requests race.

**Billing runs synchronously, as the brief allows.** The `bill` endpoint and `bill_sessions --every N` both call the same idempotent function. In production the same `bill_all_active()` call would run from Celery beat or cron. The known limit: time between a minute starting and the next billing run is talk the user hasn't paid for yet. With runs every few seconds that is a few seconds, and the next run (or `end`) charges the missed minutes as far as the wallet goes. If billing stops for half an hour and the wallet only covers five minutes, the rest of that talk is never paid for, so the billing worker needs monitoring. If one session fails to bill, the error is logged and the run carries on with the others.

**Every balance change is in a ledger.** `WalletTransaction` is append-only. Each credit (a successful recharge) and each debit (a billed minute) writes one row, in the same database transaction as the balance update. The row stores the signed amount, the balance right after the change, and a unique reference. So a wallet's balance always equals the sum of its rows, and any balance can be explained line by line from `GET /api/wallet/transactions/`. The balance column stays as the fast path that the conditional UPDATE guards. The ledger is the audit trail and the source for reconciliation. Check constraints keep credits positive, debits negative and `balance_after` non-negative.

**Small choices.**
- I used a custom user model with a `role` field rather than a separate profile table: one row per person, one place to check the role.
- Amounts are `Decimal` with 2 places. SQLite stores decimals as floats, so every balance update is rounded to 2 places in the same UPDATE. PostgreSQL keeps exact decimals.
- SQLite runs in `IMMEDIATE` transaction mode. With the default deferred mode, two requests that both read and then write (say two duplicate callbacks) can fail with "database is locked" instead of waiting. Postgres doesn't need this.

**Not built.** Refunds, provider payouts and platform commission, expiring unanswered requests, a limit on concurrent sessions per provider, HMAC-signed webhooks, and rate limiting. Each fits into the existing services without changing the design.

## Scaling

- **Locks are per row.** A billing run locks one session, and a debit updates one wallet row, so different sessions bill in parallel.
- **The API keeps no state in memory.** You can run as many app servers as you need against the same database.
- **Billing workers can overlap.** `bill(session)` is idempotent and the row lock serialises it per session, so two workers hitting the same session can't double-charge.
- **Finding live sessions stays cheap.** The partial unique index on `status = 'in_progress'` only holds live sessions, however many finished ones there are.
- **List endpoints are paginated** (20 per page), and the session list runs the same number of queries whatever its length.

For production I would run PostgreSQL only with `DEBUG` off and real secrets, bill from Celery beat or cron instead of client calls, use expiring tokens, rate-limit login and recharge, sign webhooks with an HMAC and timestamp, and run a periodic job that compares each balance with its ledger.

## Demo UI

The brief puts a frontend out of scope. I added a small page because it makes the billing easy to watch. It is one Django template with plain JS and CSS in `web/`, with no build step, and it uses the same public API.

Start the server with `task`, or with `BILLING_MINUTE_SECONDS=10`, and open http://127.0.0.1:8000/. **Open the demo accounts** signs in asha on the left and dr_rao on the right. Then:

1. Add ₹290 to the wallet and press **Pay**, which plays the gateway's success callback. **Resend** sends the same callback again and credits nothing.
2. Book dr_rao, accept on the provider side, and start the session.
3. Wait. Minute 6 can't be paid, so the system ends the session with ₹40 left.

**Run all** in the bottom bar plays the six scenarios from the brief, plus "one live session" and "rate fixed at start", against the API in about two minutes. **Details** shows every request and its JSON. **Invalid actions** in the top bar also shows the buttons the state machine forbids, so you can see the 400s.

The fonts (Archivo and Space Mono) are under the SIL Open Font License. The licence files are next to them.

## Project layout

```
config/          settings, URLs, BusinessRuleError (the 400 + code)
accounts/        custom User (role, rate_per_minute), register/login, providers list, seed_demo
wallet/          Wallet, Recharge, WalletTransaction ledger, debit/credit + callback services,
                 wallet, recharge and ledger API
consultations/   ConsultationSession state machine, SessionCharge, SessionEvent,
                 lifecycle + billing services, session API, bill_sessions command
web/             demo UI (template, JS, CSS)
```

## Deploy on Render

`render.yaml` describes one free web service and one free PostgreSQL database. In the Render dashboard choose New > Blueprint, pick this repository and apply. The build installs the requirements, collects static files, migrates and seeds the demo accounts, and gunicorn serves the app. Both secrets are generated by Render.

The blueprint turns `DEMO_MODE` on and uses 10-second billing minutes. Free plans have no background worker, so sessions are billed by the open demo page or the API, and minutes missed in between are charged on the next billing call, as far as the wallet goes. With a paid worker, run `python manage.py bill_sessions --every 5`.

## AI usage

I used AI tools while building this, as the brief allows.
