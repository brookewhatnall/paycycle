# Architecture

Paycycle uses FastAPI and one SQLite file. The UI runs in a single vanilla JavaScript file with no build step. Each database request opens and closes its own connection. There is no ORM or background worker.

Money is always an integer number of cents, signed the way the bank exports it: negative is money out. A payment's effect is `amount_cents - fee_cents`.

## Modules

| Module | Job |
|---|---|
| `paycycle/db.py` | Schema, migrations, the `ledger` view, `connect()`, backups, settings in the `meta` table. |
| `paycycle/revolut.py` | Parse a Revolut statement CSV into normalised `Row`s with stable ids. No database access. |
| `paycycle/importer.py` | Back up, insert new rows, update changed ones, apply split templates and rules, run recurring detection. |
| `paycycle/merchants.py` | `merchant_key()`: the normalised name that identifies "the same shop". |
| `paycycle/rules.py` | Categorisation rules, learning, bulk filing, splits and split templates. |
| `paycycle/catalog.py` | Groups, categories, logos, the per-cycle budget plan, rollover. All input validation for these. |
| `paycycle/cycles.py` | Pay cycle date maths. |
| `paycycle/reports.py` | The overview payload, daily spending, trends, the transaction list, the review queue. Read only. |
| `paycycle/recurring.py` | Detect repeating payments, confirm or dismiss them, track one by hand. |
| `paycycle/goals.py` | Savings goals and their progress. |
| `paycycle/digest.py` | The weekly plain-text digest. |
| `paycycle/api.py` | The JSON API under `/api/budget/`, as a FastAPI `APIRouter`. |
| `paycycle/web.py` | The standalone app: router, static files, host and origin checks, security headers. |
| `paycycle/cli.py` | The `paycycle` command. |
| `paycycle/demo.py` | Synthetic demo data, imported through the normal import path. |
| `paycycle/static/` | `budget.js` and `budget.css` (the UI), plus `index.html`, `boot.js`, `app.css` for the standalone page. |

## Data model

| Table | Holds |
|---|---|
| `transactions` | One row per statement line: id, product (account), type, started/completed time, date, description, `merchant_key`, amount, fee, currency, state, balance, `category_id`, `category_source`, `rule_id`, note, import id. |
| `groups`, `categories` | The category tree. A category has a kind (`expense`, `income`, `transfer`, `savings`), colour, icon, optional logo, `rollover` flag and `archived` flag. Nothing is deleted: archiving keeps history intact. |
| `rules` | `match_type` (`merchant`, `starts_with`, `contains`), pattern, category, origin (`learned`, `user`, `legacy`). |
| `plan`, `plan_income` | Budget per category and planned income, keyed by cycle start. |
| `recurring` | Detected or tracked repeating payments, keyed by merchant. |
| `goals` | Savings goals. |
| `splits`, `split_templates` | Lines of split payments, and a remembered split shape per merchant. |
| `imports` | One row per import with counts. |
| `meta` | Settings: `cycle_start_day`, `counted_products`, `default_income_cents`, schema version. |

`category_source` records who filed a row: `none` (not filed), `rule` (a rule or template), `user` (a person). Rules only ever change rows that are `none` or `rule`, so a choice made by hand is never overwritten.

New columns are added by small migrations in `connect()`, so an older database opens without a separate upgrade step.

### The `ledger` view

Every report reads money from one SQL view:

```sql
-- one row per unsplit payment ...
SELECT t.id txn_id, 0 line, t.date, ..., t.category_id, t.amount_cents - t.fee_cents net_cents, 0 is_split
  FROM transactions t
 WHERE NOT EXISTS (SELECT 1 FROM splits s WHERE s.txn_id = t.id)
   AND NOT (t.amount_cents = 0 AND t.fee_cents = 0)
UNION ALL
-- ... or one row per line of a split payment
SELECT t.id, s.line, t.date, ..., s.category_id, s.amount_cents, 1
  FROM splits s JOIN transactions t ON t.id = s.txn_id
```

Spending, budgets, rollover, goals, recurring detection and the review queue all use `ledger`, so they count split payments the same way. The view excludes unsplit rows where both amount and fee are zero, such as zero-amount closing lines.

## What counts as spending

Spending in a period is the negated sum of `net_cents` from `ledger` rows that are:

- in EUR (other currencies are stored and listed but not added up),
- in a counted product (by default only `Current`, see [importing.md](importing.md)),
- filed under an `expense` category, or not filed at all and money out.

A refund filed under an expense category lowers that category's spending. Income, transfers and savings moves are never spending. Savings moves show separately as "moved to savings".

## How categorisation learns

1. A rule matches a payment's `merchant_key`. `merchant_key()` lowercases the description, normalises Unicode, collapses any run of three or more digits to `#` (card terminal numbers, order references) and squeezes punctuation to single spaces. "Online Order 4471023" becomes `online order #`, so every order from that shop shares a key.
2. When several rules match, the most specific wins: an exact `merchant` rule, then the longest `starts_with`, then the longest `contains`, then the oldest.
3. When you file a payment (or a merchant in the review queue) with "remember" on, Paycycle writes a `merchant` rule with origin `learned` and re-files every other unfiled or rule-filed payment from the same merchant.
4. On import, new rows get split templates first, then rules.
5. Deleting a rule un-files the rows it filed and runs the remaining rules over them again.
6. Filing a single payment with "remember" off is a one-off: it is marked `user` and no rule is written.

## Recurring detection

After each import, `recurring.detect()` looks at counted EUR money-out rows that are unfiled or in an expense category, grouped by merchant:

1. Add up payments per day. A merchant needs at least three distinct days.
2. Take the median gap between days and match it to a cadence: 7 days (±2), 14 (±3), 30 (±4), 91 (±10) or 365 (±20).
3. At least two gaps must fit the cadence. For longer histories, the threshold is roughly two thirds of the gaps, rounded to the nearest whole gap.
4. The typical amount is the median. If the largest and smallest differ by more than 50% of it, the merchant is skipped. Over 5% sets the `varies` flag ("about €65").
5. If the last payment is older than two cadences plus the tolerance, the payment has stopped and is skipped.
6. The first guess for kind is `bill` at €40 or more, otherwise `subscription`. You can change it.

Detected payments start as suggestions. Confirmed ones count as bills due: the overview projects each confirmed payment forward by its cadence and lists those that fall between the newest imported day and the end of the cycle. Dismissed ones stay dismissed. You can also mark any payment as recurring by hand.

## Cycles, budgets and rollover

**Cycles.** With start day `d` (1 to 28), the cycle containing a date starts on day `d` of that month if the date is on or after day `d`, otherwise on day `d` of the month before. It ends the day before the next start. With `d = 10`, 3 March falls in 10 February to 9 March.

**Plan carry-forward.** A budget row is stored for the cycle where you set it. Later cycles without their own row use the most recent earlier row. Changing a budget this cycle never rewrites past cycles.

**Rollover.** For a category with rollover on:

```
carried_in(C) = available(P) - spent(P)        P = the cycle before C
available(C)  = planned(C) + carried_in(C)
```

The chain starts at zero in the category's first planned cycle and is computed on the fly (nothing is stored), looking back at most 60 cycles. A negative carry means last cycle was overspent and this cycle's budget is smaller. Categories without rollover have `available = planned`.

**Budget left before payday (`safe_to_spend` in the API).**

```
left                 = sum(available) - spending in budgeted categories
bills_due_unbudgeted = confirmed bills still due this cycle that are not filed under a budgeted category
safe_to_spend        = left - bills_due_unbudgeted
per_day              = max(safe_to_spend, 0) // days left in the cycle
```

Paycycle does not subtract upcoming bills in budgeted categories separately. Those bills are covered by the category's budget.
Only active expense categories with a positive plan or nonzero carry count as budgeted, even if the resulting available amount is zero or negative. Spending in other expense categories and uncategorised outflows appear in total spending but do not reduce `left`. This is not a bank balance.

## Splits

A split replaces a payment's single category with 2 to 10 lines. Each line has a category, a non-zero amount with the payment's sign, and an optional note. The lines must add up exactly to `amount_cents - fee_cents`.

- A split row has `category_id = NULL` and `category_source` `user` (or `rule` when a template made it). Rules never touch it and it never appears in the review queue.
- With "remember" on, Paycycle saves the split as a template for that merchant. A later import from the same merchant **with exactly the same amount** is split the same way. A different amount does not use the template.
- Filing a split payment to one category removes the split. Removing a split also removes the merchant's template.
- Merging two categories moves split lines and templates along with everything else.

## Goals

A goal tracks progress in one of three ways:

- **A savings category.** Saved = start amount + money moved into that category (money taken back out counts down).
- **A product balance.** Saved = start amount + the newest balance of that account in the statement, interest included. Good for a savings pocket.
- **By hand.** Saved = the start amount you type in.

With a target date, `per_cycle_needed = ceil(remaining / cycles left)`, counting the current cycle through the cycle that contains the target date. `on_track` compares this cycle's contribution with that number.

## Imports and backups

`importer.import_csv()` makes a backup in `backups/` next to the database before it writes (the last 20 are kept), then does all inserts and updates in one SQLite transaction. Row ids come from a hash of product, start time, description, amount and currency, plus a counter for identical lines, so re-importing an overlapping statement updates rows instead of duplicating them.

## The web app

`paycycle.web.create_app()` builds a FastAPI app with:

- the `/api/budget` router,
- `/` serving `static/index.html`, and `/static/` for the UI files,
- a middleware that answers 421 for a `Host` that is not loopback or listed in `PAYCYCLE_ALLOWED_HOSTS` (protection against DNS rebinding), and 403 for `POST`, `PUT`, `PATCH` or `DELETE` requests whose `Origin` (or, without one, `Referer`) names a different host and port,
- `Content-Security-Policy: default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer` and `X-Frame-Options: DENY` on every response, and `Cache-Control: no-store` on the API.

Requests with neither `Origin` nor `Referer` are allowed, because browsers always send `Origin` on those methods and command-line tools such as `curl` send neither.

## The UI

`budget.js` exposes `window.budgetTab = {open(api), clear()}` and renders seven screens (Overview, Transactions, Review, Categories, Recurring, Goals, Import) into `#view-budget-root`. It builds the DOM with `textContent` and attributes only (no HTML strings), sets colours and sizes through the CSSOM so a strict CSP is enough, and draws charts as inline SVG. The current screen is kept in the URL hash (`#budget/review`), so a reload or a bookmark opens the same screen.
