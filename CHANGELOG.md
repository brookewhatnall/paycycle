# Changelog

All notable changes to this project are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses [semantic versioning](https://semver.org/).

## [0.2.0] - 2026-12-12

### Added
- Start a temporary fictional budget with `paycycle serve-demo`. It listens on loopback and blocks CSV imports.
- Install from source with `scripts/install.sh`. The optional Hermes Agent and OpenClaw skill reads three budget views without copying or migrating the database.
- Regenerate the standalone screenshots with `scripts/capture_demo.py`.

### Changed
- Overview and CLI summaries distinguish total spending from spending in budgeted categories and explain what is left. Budget calculations are unchanged.
- The demo Import screen links to instructions for importing into your own budget.

### Fixed
- Automatic backups go next to the database the connection has open, even when `PAYCYCLE_DB` points elsewhere.

## [0.1.0] - 2026-12-10

First public release.

### Added

- Pay cycles that run from a configurable payday (day 1 to 28) to the day before the next one.
- Revolut statement CSV import with stable row ids, pending-to-completed updates, and a backup before each import.
- Categories in groups with colours, emoji or a logo, and four kinds: expense, income, transfer, savings.
- Rules that learn from filing a merchant once, plus user rules (exact merchant, starts with, contains).
- A review queue of unfiled merchants.
- Budgets per category that carry forward to later cycles, with optional rollover of unspent or overspent amounts.
- Safe to spend before payday, and spending compared with the same day of the last cycle.
- Split payments across categories, with split templates for repeat payments of the same amount.
- Recurring payment detection (weekly to yearly), confirmation and bills due.
- Savings goals by category, by account balance, or by hand, with the amount needed per cycle.
- A weekly plain-text digest.
- Web UI (overview, transactions, review, categories, recurring, goals, import) that works at phone width.
- Standalone server (`paycycle serve`) bound to 127.0.0.1, with a host allow-list, a cross-origin write check and a strict Content Security Policy.
- `paycycle demo`, which builds a database of made-up data through the normal import path.
- Command line: `import`, `summary`, `review`, `file`, `categories`, `recurring`, `transactions`, `goals`, `digest`, `backup`, `serve`, `demo`, with `--json` and `--db`.
