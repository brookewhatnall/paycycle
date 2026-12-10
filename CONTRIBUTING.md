# Contributing

Thanks for helping. Bug reports, bank parsers and small focused pull requests are all welcome.

## Set up

```sh
git clone https://github.com/<you>/paycycle.git
cd paycycle
python3 -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"
```

Run the app against demo data while you work:

```sh
paycycle --db /tmp/paycycle-dev.db demo --force
paycycle --db /tmp/paycycle-dev.db serve --port 8781
```

The server reads `paycycle/static/` from disk, so a browser reload picks up changes to `budget.js` and `budget.css`.

## Tests

```sh
python -m pytest -q            # Python: API, import, rules, cycles, rollover, splits, goals, web guards, CLI
node --test tests/*.test.js    # JavaScript helpers in budget.js (Node 20 or newer)
```

CI runs both on every push, with Python 3.11, 3.12 and 3.13.

## Guidelines

- **Money is integer cents.** Never use floats for amounts. Parse with `money.to_cents()`.
- **Read money from the `ledger` view**, not from `transactions` directly, so splits and zero rows are handled the same way as everywhere else.
- **Validate on the server.** `catalog.py`, `goals.py` and `rules.py` check every input. The browser is never trusted.
- **Keep the UI dependency free.** `budget.js` is one plain file with no build step. Build DOM with `textContent` and attributes (no HTML strings), and set styles through the CSSOM, because the page runs under a CSP without `unsafe-inline`.
- **Scope CSS** under `#view-budget-root` and prefix classes with `bt-`, so the UI can be embedded in other pages.
- **Never commit real financial data.** Test fixtures and demo data are made up. Use fictional merchants and round numbers.
- Add or update tests with every change in behaviour.

## Adding a bank format

See [docs/importing.md](docs/importing.md#adding-another-bank). A parser plus a synthetic fixture and tests is a self-contained pull request.

## Commit messages

Short imperative subject line ("Add N26 CSV parser"), then a body if the why is not obvious.
