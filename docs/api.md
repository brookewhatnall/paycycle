# API reference

The standalone app (`paycycle serve`) exposes the API at `http://127.0.0.1:8780/api/budget/`. Endpoints return JSON unless noted below. To use the API in another app, mount the `APIRouter` (`paycycle.api.router`).

- **Money** is an integer number of cents everywhere, negative for money out (the same sign as the bank's CSV). A payment's effect is `amount_cents - fee_cents`.
- **Dates** are `YYYY-MM-DD`.
- **Success:** a single object returns `{"ok": true, ...fields}`. List responses use `{"ok": true, "rows": [...]}`.
- **Errors:** `{"ok": false, "error": "readable message"}` with status **400** (bad input), **404** (unknown id) or **422** (the file is not a supported statement). Bad numbers in the query string are a 400 with the same shape.
- **Authentication:** the router has none. The standalone app adds a host allow-list (421) and a cross-origin write check (403), but no login. If you mount the router yourself, provide authentication and a cross-origin check.

The examples come from the test fixture `tests/fixtures/revolut_sample.csv` (made-up data) with one category, "Eating out", budgeted at €100 and rollover on. The cycle starts on the 10th. The €200 move to a savings pocket is not filed yet, so it still counts as uncategorised spending.

## Overview

### GET `/summary?cycle=YYYY-MM-DD`

`cycle` is optional (default: the cycle containing today). Any date inside a cycle selects that cycle.

```json
{"ok": true,
 "cycle": {"start": "2026-11-10", "end": "2026-12-09", "label": "10 Nov – 9 Dec 2026", "day": 7, "days": 30,
           "is_current": false, "coverage_until": "2026-11-16", "partial": true},
 "prev": {"start": "2026-10-10", "label": "10 Oct – 9 Nov 2026"},
 "cycles": [{"start": "2026-11-10", "label": "10 Nov – 9 Dec 2026"}, {"start": "2026-12-10", "label": "10 Dec 2026 – 9 Jan 2027"}],
 "totals": {"spent": 35244, "spent_budgeted": 4700, "spent_unbudgeted": 30544, "spent_prev_same_day": 0, "spent_prev_full": 0,
            "budgeted": 10000, "planned": 10000, "carried_in": 0,
            "left": 5300, "bills_due": 0, "bills_due_unbudgeted": 0, "safe_to_spend": 5300, "per_day": 0, "days_left": 0,
            "income": 0, "income_planned": 240000, "saved": 0, "uncategorized_count": 5, "non_eur_count": 0},
 "groups": [{"id": 1, "name": "Food", "colour": "#f5b454", "icon": "🍜", "spent": 4700, "budget": 10000,
             "prev_same_day": 0, "prev_full": 0,
             "categories": [{"id": 1, "name": "Eating out", "colour": "#ff8800", "icon": "🍔", "has_logo": false,
                             "kind": "expense", "spent": 4700, "budget": 10000, "prev_same_day": 0, "prev_full": 0,
                             "count": 2, "rollover": true, "planned": 10000, "carried_in": 0}]}],
 "ungrouped": [],
 "uncategorized": {"spent": 30544, "count": 5},
 "daily": {"this": [0, 4700, 4120, 20000, 0, 5025, 1399, 0, "...one value per day of the cycle"], "prev": ["..."]},
 "upcoming": [],
 "goals": []}
```

- `cycles`: every cycle from the first imported transaction to the current one, oldest first (at most 36), for a cycle picker.
- `coverage_until`: the newest transaction date, or `null` with no data. `partial`: the cycle ends after it.
- `day`: the day of the cycle the data reaches, `0` to `days`.
- `spent_prev_same_day` and `prev_same_day`: the previous cycle over its first `day` days. `daily.this` and `daily.prev` have one value per day of the whole cycle.
- A category's `budget` is what is **available**: `planned + carried_in` (rollover). `totals.budgeted` sums those, `totals.planned` sums the plans, `totals.carried_in` sums the carry (can be negative).
- `spent = spent_budgeted + spent_unbudgeted`. Budgeted categories are active expense categories with a positive plan or nonzero rollover, even when their available amount is zero or negative. `spent_unbudgeted` includes uncategorised outflows and spending in all other expense categories.
- `left = budgeted - spent_budgeted`. Spending outside budgets does not reduce `left`.
- `bills_due`: confirmed recurring payments due after `coverage_until` and up to the cycle end, projected forward by cadence. `bills_due_unbudgeted`: the part filed under no budgeted category.
- `safe_to_spend = left - bills_due_unbudgeted`. This is a budget figure, not a bank balance. `per_day = max(safe_to_spend, 0) // days_left` when days remain, otherwise zero. `days_left` counts today to the cycle end.
- `saved`: net money moved into savings categories (negative when more came back out).
- `uncategorized_count`: unfiled counted rows, in and out. `uncategorized.spent`: unfiled money out.
- `goals`: active goals, same objects as `GET /goals`.
- Categories with nothing spent, budgeted or carried in either cycle are left out, and so are empty groups.

### GET `/trends?n=6&category=ID&group=ID`

The last `n` cycles (2 to 24, default 6) ending with the current one, oldest first.

```json
{"ok": true, "cycles": [
  {"start": "2026-11-10", "label": "10 Nov – 9 Dec 2026", "partial": true, "spent": 35244, "budget": 10000,
   "by_group": {"uncategorized": 30544, "1": 4700}},
  {"start": "2026-12-10", "label": "10 Dec 2026 – 9 Jan 2027", "partial": true, "spent": 0, "budget": 15300, "by_group": {}}]}
```

`by_group` appears only without a filter. Keys are group ids as strings, plus `"ungrouped"` and `"uncategorized"`.

### GET `/digest`

`{"ok": true, "text": "Budget week — 10 Dec–9 Jan, day 1 of 31\nSpent €0 ..."}`. Plain text, at most 900 characters.

## Transactions

### GET `/transactions?cycle&q&category&uncategorized=1&day&limit&offset`

Newest first. `limit` 1 to 200 (default 100). `q` searches the description literally. `category` also matches split lines in that category. `uncategorized=1` returns unfiled, unsplit rows.

```json
{"ok": true, "total": 8, "rows": [
  {"id": "rv_e68807a6a7778658957b0b0c", "date": "2026-11-16", "description": "StreamFlix.com",
   "merchant_key": "streamflix com", "type": "CARD_PAYMENT", "amount_cents": -1399, "fee_cents": 0, "currency": "EUR",
   "product": "Current", "state": "COMPLETED", "category_id": null, "category_source": "user", "note": "",
   "counted": true,
   "split": [{"line": 1, "category_id": 1, "amount_cents": -1000, "note": ""},
             {"line": 2, "category_id": 2, "amount_cents": -399, "note": "family plan share"}]}]}
```

`counted`: EUR, a counted product, and not a zero row.

### PATCH `/transactions/{id}`

Body: `{"category_id": int|null, "remember": true}` and/or `{"note": "up to 200 characters"}`. `remember` defaults to `true`: Paycycle learns the merchant and re-files its other rows that were not filed by hand. Filing a split row to one category removes the split.

```json
{"ok": true, "id": "rv_...", "rule_id": 1, "also_filed": 1, "note": "team lunch"}
```

### POST `/transactions/bulk`

`{"ids": ["...", up to 500], "category_id": int|null, "remember": false}` returns `{"ok": true, "updated": 2, "also_filed": 0}`. All or nothing: one unknown id returns 404 and changes nothing.

### PUT `/transactions/{id}/split`

```json
{"lines": [{"category_id": 1, "amount_cents": -1000, "note": ""}, {"category_id": 2, "amount_cents": -399}], "remember": true}
```

Send 2 to 10 lines. Each amount must be non-zero and have the same sign as the payment. Together they must add up to `amount_cents - fee_cents` (otherwise 400, "split lines add up to X cents but the payment is Y cents"). With `remember` (default `true`), Paycycle saves the split as a template. It uses that template for later imports from the same merchant **with the same amount**.

Returns `{"ok": true, "id": "rv_...", "split": [...lines]}`.

### DELETE `/transactions/{id}/split`

Removes the split and the merchant's template. The row goes back to rules and review. Returns `{"ok": true, "id": "rv_...", "split": null}`.

## Review and import

### GET `/review`

```json
{"ok": true, "rows": [{"merchant_key": "quickbite", "label": "QuickBite", "count": 2, "total_cents": -4700,
                       "first": "2026-11-11", "last": "2026-11-11"}]}
```

Unfiled counted rows grouped by merchant, most payments first. `label` is the newest description.

### POST `/review`

`{"merchant_key": "quickbite", "category_id": 1}` files every payment from the merchant and remembers it. Returns `{"ok": true, "rule_id": 1, "filed": 2}`.

### POST `/import`

`{"filename": "statement.csv", "text": "<CSV text>"}`, up to 5 MB. The database is backed up first.

```json
{"ok": true, "import_id": 1, "new": 8, "updated": 0, "skipped": 1, "auto_filed": 0, "uncategorized": 7}
```

`auto_filed` counts rows filed by rules and split by templates. `uncategorized` counts all unfiled counted rows after the import. A file in another format returns 422 with the parser's message.

### GET `/imports`

The last 20 imports, newest first: `{"ok": true, "rows": [{"id": 1, "created_at": "...", "filename": "s.csv", "via": "tab", "rows_total": 9, "rows_new": 8, "rows_updated": 0, "rows_skipped": 1}]}`. `via` is `tab` for the web UI and `chat` for the command line.

## Categories

### GET `/catalog?archived=1`

```json
{"ok": true,
 "groups": [{"id": 1, "name": "Food", "colour": "#f5b454", "icon": "🍜", "sort": 0, "archived": false,
             "categories": [{"id": 1, "group_id": 1, "name": "Eating out", "kind": "expense", "colour": "#ff8800",
                             "icon": "🍔", "has_logo": false, "sort": 0, "archived": false, "rollover": true}]}],
 "ungrouped": [{"id": 2, "group_id": null, "name": "Savings", "kind": "savings", "colour": "#8b93a7", "icon": "",
                "has_logo": false, "sort": 0, "archived": false, "rollover": false}]}
```

| Method and path | Body | Returns |
|---|---|---|
| POST `/groups` | `{"name", "colour"?, "icon"?}` | group |
| PATCH `/groups/{id}` | any of `name, colour, icon, archived` | group |
| POST `/groups/{id}/archive` | none | group (its categories become ungrouped) |
| POST `/groups/{id}/move` | `{"direction": "up" or "down"}` | group |
| POST `/categories` | `{"name", "group_id"?, "kind"?, "colour"?, "icon"?, "rollover"?}` | category |
| PATCH `/categories/{id}` | any of `name, group_id, kind, colour, icon, rollover, archived` | category |
| POST `/categories/{id}/archive` | none | category |
| POST `/categories/{id}/move` | `{"direction"}` (within its group) | category |
| POST `/categories/{id}/merge` | `{"into": id}` | the destination category. Transactions, rules, split lines, templates, budgets, recurring payments and goals move over, budgets are added together per cycle, and the source is archived. |
| GET `/categories/{id}/logo` | none | image bytes, 404 if none |
| PUT `/categories/{id}/logo` | `{"data_url": "data:image/png;base64,..."}` | category. PNG, JPEG or WebP up to 256 KB, checked by content. SVG is refused. |
| DELETE `/categories/{id}/logo` | none | category |

Validation: names are 1 to 40 characters and unique ignoring case (archived ones included), colours are `#rrggbb`, icons at most 8 characters, kind is `expense`, `income`, `transfer` or `savings`, and the group must exist and not be archived.

## Budgets

### GET `/plan?cycle=`

### PUT `/plan`

```json
{"cycle": "2026-11-10", "income_cents": 240000, "items": [{"category_id": 1, "amount_cents": 10000}]}
```

`cycle` must be a cycle start. The rows are stored for that cycle and later cycles inherit them. Both calls return:

```json
{"ok": true, "cycle": "2026-11-10", "income_cents": 240000, "items": {"1": 10000},
 "available": {"1": {"planned": 10000, "carried_in": 0, "available": 10000}}}
```

`items`: effective budgets above zero for active expense categories, keyed by category id. `available`: the rollover view, including categories with a carry but no budget.

## Rules

- GET `/rules` returns `{"ok": true, "rows": [{"id": 1, "match_type": "merchant", "pattern": "quickbite", "category_id": 1, "origin": "learned", "created_at": "...", "category_name": "Eating out", "files_now": 2}]}`.
- POST `/rules` with `{"match_type": "merchant"|"starts_with"|"contains", "pattern", "category_id"}` adds a rule (origin `user`), re-files, and returns `{"ok": true, "id": 3, "filed": 1}`.
- DELETE `/rules/{id}` returns `{"ok": true, "id": 3, "refiled": 1}`.

## Recurring payments

- GET `/recurring` returns `{"ok": true, "rows": [...], "dismissed": [...]}`. Rows are confirmed first, then suggestions by due date:
  `{"merchant_key": "streamflix com", "label": "StreamFlix.com", "kind": "subscription", "status": "confirmed", "cadence_days": 30, "typical_cents": 1399, "varies": false, "last_date": "2026-11-16", "next_due": "2026-12-16", "category_id": null, "updated_at": "..."}`
- PATCH `/recurring/{merchant_key}` with any of `{"status": "detected|confirmed|dismissed", "kind": "bill|subscription|other", "label": "1-60 characters"}` returns the row.
- POST `/recurring/track` with `{"transaction_id", "cadence_days": 7|14|30|91|365, "kind"}` marks a payment as recurring by hand and returns the row (status `confirmed`).

## Goals

- GET `/goals?archived=1` returns `{"ok": true, "rows": [goal, ...]}`.
- POST `/goals` with `{"name", "target_cents", "target_date"?, "category_id"? or "product"?, "start_cents"?, "colour"?, "icon"?}` returns the goal.
- PATCH `/goals/{id}` with any of those fields, or `archived`, returns the goal.
- POST `/goals/{id}/archive` returns the goal.

```json
{"ok": true, "id": 1, "name": "Rainy-day fund", "colour": "#5fc6e8", "icon": "🎯", "target_cents": 500000,
 "saved_cents": 20000, "remaining_cents": 480000, "this_cycle_cents": 0, "per_cycle_needed": 80000, "cycles_left": 6,
 "target_date": "2027-06-01", "on_track": false, "done": false, "category_id": 2, "product": null,
 "start_cents": 0, "archived": false}
```

- With `category_id` (a savings-kind category): saved = `start_cents` + money moved into the category, minus money taken back out.
- With `product` (an account name from the statement): saved = `start_cents` + that account's newest balance. `this_cycle_cents` is the change in balance during the current cycle.
- `category_id` and `product` cannot both be set (400). With neither, saved = `start_cents`.
- `per_cycle_needed`, `cycles_left` and `on_track` are `null` without a `target_date`.

### GET `/products`

Every account seen in the statements with its newest EUR balance, for the goal editor:

`{"ok": true, "rows": [{"product": "Current", "last_balance_cents": 209756, "last_date": "2026-11-16", "counted": true}, {"product": "Savings", "last_balance_cents": 20000, "last_date": "2026-11-13", "counted": false}]}`

## Settings

- GET `/settings` returns `{"ok": true, "cycle_start_day": 10, "default_income_cents": 0, "counted_products": "Current"}`.
- PATCH `/settings` with any of `{"cycle_start_day": 1-28, "default_income_cents": int, "counted_products": "Current,Savings"}` returns the same shape.
