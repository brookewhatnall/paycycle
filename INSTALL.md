# Try Paycycle with an agent

The optional Paycycle skill reads cycle summaries, category budgets and savings goals in Hermes Agent or OpenClaw. Start with a fictional budget: the results will appear in the conversation and may reach the configured model provider.

## Make a fictional budget for the helper

[Install Paycycle](README.md#quick-start) first, then run these commands from the source folder. Use `demo` here because it leaves a fictional database for the helper to read. The separate `serve-demo` command in the README uses its own temporary database.

```sh
. .venv/bin/activate
fictional=$(mktemp -d) && export PAYCYCLE_DB="$fictional/budget.db" && paycycle demo
python skills/paycycle/read.py summary
```

Compare the result with `paycycle summary` while `PAYCYCLE_DB` still points to the fictional database. The helper also accepts `categories` and `goals`. Keep the database while you use the skill, then delete the directory created by `mktemp`.

## Add the skill to an agent

On the machine running the agent, set `destination` to the path for the Paycycle skill:

- Hermes Agent: `${HERMES_HOME:-$HOME/.hermes}/skills/paycycle`. If you use a named profile, use that profile's skills directory.
- OpenClaw: `$HOME/.openclaw/skills/paycycle`, or `skills/paycycle` under the active workspace.

```sh
destination="${HERMES_HOME:-$HOME/.hermes}/skills/paycycle"
mkdir -p "$(dirname "$destination")" &&
  mkdir "$destination" &&
  cp skills/paycycle/SKILL.md skills/paycycle/read.py "$destination/"
```

If the destination exists, the command leaves it alone. Inspect the existing skill before replacing it.

Start a fresh agent session with `PAYCYCLE_DB` pointing to the fictional database and the Paycycle virtual environment first on `PATH`. If the agent service or desktop app does not inherit your shell environment, set `PAYCYCLE_DB` in the agent process and tell the agent the absolute path to the virtual environment's Python interpreter.

Ask in a private conversation: “How much is safe to spend in my fictional Paycycle budget?”

## Access to real budgets

Use a real budget only if you want its requested totals and labels to enter the agent conversation. The helper opens the explicitly chosen, up-to-date SQLite database in read-only mode. It does not copy, create or migrate it. SQLite may create or use its normal `-wal` and `-shm` sidecars. Do not select an untrusted database. The skill does not restrict any other shell or file access the agent already has.

To remove the integration, delete only the skill directory you created. This does not remove Paycycle or its budget.
