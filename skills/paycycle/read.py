"""Read an existing Paycycle database without copying it or running migrations."""
import argparse
from contextlib import closing
import os
from pathlib import Path
import sqlite3


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("view", choices=("summary", "categories", "goals"))
    args = parser.parse_args()
    db = os.getenv("PAYCYCLE_DB")
    if not db or not Path(db).expanduser().is_file():
        parser.error("Set PAYCYCLE_DB to an existing local Paycycle database.")
    try:
        from paycycle.cli import cmd_categories, cmd_goals, cmd_summary
    except ImportError:
        parser.error("Run this helper with the Python interpreter from your Paycycle installation.")
    views = {"summary": cmd_summary, "categories": cmd_categories, "goals": cmd_goals}
    uri = Path(db).expanduser().resolve().as_uri() + "?mode=ro"
    try:
        with closing(sqlite3.connect(uri, uri=True, timeout=5)) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA trusted_schema = OFF")
            connection.execute("PRAGMA query_only = ON")
            connection.execute("BEGIN")  # Keep the report's queries on one SQLite read snapshot.
            views[args.view](connection, argparse.Namespace(cycle=None, json=False))
    except (sqlite3.Error, ValueError, LookupError):
        parser.error("Paycycle could not read this view. Check the database version and permissions locally.")


if __name__ == "__main__":
    main()
