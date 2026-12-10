# Paycycle

A local budgeting app where the month runs from payday to payday.

![Paycycle overview: safe to spend before payday, spending against last cycle, and where the money went](docs/screenshots/overview-desktop.png)

Paycycle reads your bank's CSV statement, sorts each payment into your categories, and shows how much you can still spend before the next payday. It runs on your own computer, keeps everything in one SQLite file, and never connects to your bank.

## Why

- **Budgets follow payday, not the calendar.** If you are paid on the 10th, your budget month is the 10th to the 9th. Every total, chart and budget uses that cycle. The start day is a setting (1 to 28).
- **Local first.** Your statements stay on your machine in a single SQLite file. You do not need an account, and the web page loads nothing from other servers.
- **No bank connection.** You export a CSV from your banking app and import it. Nothing holds your bank login.

## Features

| | |
|---|---|
| **Safe to spend** | What is left in your budgets this cycle, minus bills still due that no budget covers, and the amount per day until payday. |
| **Cycle comparison** | Spending so far against the same day of the last cycle, as a running total and day by day. |
| **Learning categories** | File a payment once and Paycycle remembers the merchant. Later imports file it for you. You can add your own rules (exact merchant, starts with, contains). |
| **Review queue** | New merchants wait in one list, grouped, so you file each one once instead of row by row. |
| **Budget builder** | Groups, categories with colours, emoji or a logo, and a budget per category. A budget carries forward to later cycles until you change it. |
| **Rollover** | Turn it on for a category and what you did not spend carries into the next cycle. Overspending carries too, as a negative amount. |
| **Splits** | Spread one payment across several categories, such as a housemate paying back rent and shopping. The next payment from the same merchant with the same amount is split the same way. |
| **Recurring payments** | Paycycle spots payments that repeat weekly, fortnightly, monthly, quarterly or yearly. Confirm the real ones and they count as bills due. |
| **Goals** | Track savings by an account's balance (such as a savings pocket), by a savings category, or by hand. With a target date you see what you need to put aside each cycle. |
| **Weekly digest** | A short plain-text summary for a chat message or email. |
| **Command line** | Import, file, list and summarise from the terminal, with JSON output for scripts. |
| **Phone layout** | The same screens work at phone width. |

## Screenshots

| | |
|---|---|
| ![Overview on a phone](docs/screenshots/overview-phone.png) | ![Review queue with category suggestions](docs/screenshots/review.png) |
| Overview on a phone | Review: file new merchants once |
| ![Budget builder with groups, categories and rollover](docs/screenshots/categories.png) | ![Transactions with a split payment opened](docs/screenshots/transactions-split.png) |
| Categories and budgets, with rollover | Transactions, with a split payment |
| ![Savings goals](docs/screenshots/goals.png) | ![Recurring payments, suggested and tracked](docs/screenshots/recurring.png) |
| Goals | Recurring payments |

All screenshots use the built-in demo data. The merchants and amounts are made up.

For a short tour, open [docs/presentation.html](docs/presentation.html) in a browser and use the arrow keys.

## Quick start

You need Python 3.11 or newer.

```sh
git clone https://github.com/<you>/paycycle.git
cd paycycle
python3 -m venv .venv
. .venv/bin/activate
pip install -e .
paycycle demo        # writes a database with made-up data
paycycle serve       # http://127.0.0.1:8780
```

Open <http://127.0.0.1:8780>. When you are done exploring, start your own budget with a fresh database:

```sh
paycycle demo --force   # rebuild the demo at any time
export PAYCYCLE_DB=~/budget/paycycle.db   # or keep the default location
paycycle serve
```

`python -m paycycle` works the same as `paycycle`.

The demo picks a payday that puts today about two thirds into a cycle, so every chart has data. Use `paycycle demo --payday 10` to pin it.

## Import your statement

Paycycle reads Revolut's statement CSV today. In the Revolut app go to the account, then **Statement**, choose **Excel/CSV**, pick the date range and export.

Then either drop the file on the **Import** screen or run:

```sh
paycycle import ~/Downloads/account-statement.csv
```

Importing the same rows again is safe: existing rows are matched and updated (a pending payment that has since completed is updated, not duplicated). Paycycle backs up the database before every import.

[docs/importing.md](docs/importing.md) explains the columns, which accounts count toward spending, how moves to savings pockets are handled, and how to add a parser for another bank.

## Command line

| Command | What it does |
|---|---|
| `paycycle serve [--host H] [--port P]` | Run the web app (default `127.0.0.1:8780`). |
| `paycycle demo [--force] [--payday DAY]` | Create a database with made-up demo data. |
| `paycycle import FILE` | Import a statement CSV. |
| `paycycle summary [--cycle DATE]` | This cycle's numbers: spent, budgets, safe to spend, per category. |
| `paycycle review` | Merchants that still need a category. |
| `paycycle file MERCHANT_KEY CATEGORY` | File every payment from a merchant and remember it. |
| `paycycle categories` | Groups, categories and this cycle's budgets. |
| `paycycle recurring` | Tracked and suggested recurring payments. |
| `paycycle transactions [--cycle D] [--category NAME] [--q TEXT] [--limit N]` | List payments. |
| `paycycle goals` | Savings goals and progress. |
| `paycycle digest` | The weekly digest text. |
| `paycycle backup` | Copy the database to `backups/` next to it and print the path. |

Every command takes `--json` for machine-readable output and `--db PATH` to use another database file. Exit codes: 0 ok, 1 file or format problem, 2 bad input.

## Configuration

| Setting | Default | Where |
|---|---|---|
| Database file | `$XDG_DATA_HOME/paycycle/paycycle.db` (usually `~/.local/share/paycycle/paycycle.db`) | `PAYCYCLE_DB` or `--db` |
| Listen address | `127.0.0.1` | `paycycle serve --host`, or `PAYCYCLE_HOST` |
| Port | `8780` | `paycycle serve --port`, or `PAYCYCLE_PORT` |
| Extra host names | none (only `localhost`, `127.0.0.1`, `[::1]`) | `PAYCYCLE_ALLOWED_HOSTS=budget.example.lan,192.168.1.20` |
| Cycle start day | 10 | Settings in the API, see below |
| Accounts that count | `Current` | Settings |
| Default planned income | 0 | Settings. The income box on the Categories screen sets it per cycle. |

Cycle start day, counted accounts and default income live in the database. Change them with the API:

```sh
curl -X PATCH http://127.0.0.1:8780/api/budget/settings \
  -H 'Content-Type: application/json' \
  -d '{"cycle_start_day": 25, "counted_products": "Current"}'
```

The start day is limited to 1 to 28 so every month has it.

## Embedding in another app

The UI is two plain files, `paycycle/static/budget.js` and `budget.css`, with no build step and no dependencies. Any page can host it:

```html
<link rel="stylesheet" href="budget.css">
<div id="view-budget-root"></div>
<script src="budget.js"></script>
<script>
  // api(path, {method, body}) must resolve to {status, ok, data}
  window.budgetTab.open(api);
  // later, when the view is hidden:
  window.budgetTab.clear();
</script>
```

- `open(api)` renders into `#view-budget-root`. `api` is your fetch wrapper. Paycycle calls it with paths under `/api/budget/` and, for writes, a `method` and a JSON-ready `body`.
- `clear()` stops timers and closes any open sheet or menu.
- All CSS is scoped under `#view-budget-root` with `bt-` class names. It reads colour and font variables (`--bg`, `--text`, `--accent`, `--font` and so on) from the host page. `paycycle/static/app.css` defines a complete set.
- The script uses no inline styles or scripts, so it runs under a strict Content Security Policy.

On the server side, include the FastAPI router in your app:

```python
from fastapi import FastAPI
from paycycle.api import router

app = FastAPI()
app.include_router(router)      # serves /api/budget/*
```

The router has no authentication and no cross-site request checks of its own. Your app must provide both. `paycycle/web.py` shows the checks the standalone app uses.

## Architecture

Python and SQLite on the server, one vanilla JavaScript file in the browser.

- `revolut.py` parses the CSV into normalised rows with stable ids. `importer.py` inserts or updates them, applies rules and split templates, and runs recurring detection.
- A SQL view, `ledger`, gives one row per payment, or one row per line of a split payment. Every report reads money from it, so splits are counted the same way everywhere.
- `rules.py` files payments, `cycles.py` does the pay cycle dates, `catalog.py` holds categories, budgets and rollover, `reports.py` builds the overview, `goals.py` and `recurring.py` do what their names say.
- `api.py` is the JSON API, `web.py` the standalone server, `cli.py` the command line.

Money is always an integer number of cents. More in [docs/architecture.md](docs/architecture.md), and every endpoint is in [docs/api.md](docs/api.md).

## Privacy and security

- Paycycle has **no login**. Anyone who can reach the port can read and change your budget. Run it on `localhost` (the default), or put it behind your own authentication or VPN if you want to reach it from another device.
- The standalone server refuses requests for unknown host names (421) and write requests whose `Origin` or `Referer` is another site (403). This stops other web pages from using your browser to reach it. It does not replace a login.
- Pages are served with a strict Content Security Policy, `X-Frame-Options: DENY`, `nosniff` and `no-referrer`. The page loads nothing from other servers.
- The database file and its folder are created readable by your user only.
- Your data never leaves your machine. Paycycle makes no network requests of its own.

See [SECURITY.md](SECURITY.md) to report a problem.

## Roadmap

- More bank formats. Each one is a parser that turns a CSV into the same normalised rows.
- Multi-currency. Today only EUR rows count toward totals. Other currencies are imported and listed but not added up.
- Optional built-in authentication, for people who want to reach it from their phone without a VPN.
- A settings screen for the cycle start day and counted accounts.

## Contributing

Bug reports and pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md) for the dev setup and test commands.

## License

MIT. See [LICENSE](LICENSE).
