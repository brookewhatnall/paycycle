# Release checks

Paycycle ships as a standalone app. The source archive includes the installer, agent skill, screenshots and tests. The Python wheel includes the CLI and the web app. Use the source archive if you want to install the skill.

## Run the regression suite

Run from the root of the source tree. Use an unused virtual environment path if `.venv` already exists.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install '.[dev]'
.venv/bin/python -m pytest -q
node --test tests/*.test.js
```

The tests generate or import fictional fixtures only. They cover normal imports and backups, calculation and API behaviour, the demo import block, all three skill views against CLI output, and refusal to overwrite an existing install.

## Rehearse a clean install

```sh
mkdir -p .rehearsal
sh scripts/install.sh .rehearsal/clean-install
.rehearsal/clean-install/bin/paycycle serve-demo
```

Open <http://127.0.0.1:8781>, check that the header says **Demo · fictional data**, then stop it with Ctrl+C. Restarting starts a fresh fictional budget.

Use a separate fixture for [the helper check](../INSTALL.md#make-a-fictional-budget-for-the-helper). Never use a real budget or log into an agent to verify a release.

## Regenerate the screenshots

The capture script starts and stops the installed demo. It checks the fictional-data label and budget breakdown at desktop and phone widths, opens the split payment, and checks for import instructions instead of a file chooser. It rejects requests outside the demo origin and checks that the demo leaves the configured budget path untouched and cleans up its temporary database.

```sh
.venv/bin/python -m pip install playwright==1.61.0
.venv/bin/python -m playwright install chromium
.venv/bin/python scripts/capture_demo.py \
  --paycycle .rehearsal/clean-install/bin/paycycle --output docs/screenshots
```

If Chromium is already installed, set `PAYCYCLE_CHROMIUM` to its absolute executable path before running the capture script. Screenshot dates and amounts can change because the fictional budget is generated relative to the day you run it.

## Build and review the archives

```sh
.venv/bin/python -m pip install build
.venv/bin/python -m build --outdir .rehearsal/dist
```

Before publishing, inspect both archive manifests. Check for the license, app code and assets. The source archive must also have `INSTALL.md`, `scripts/install.sh`, `skills/paycycle/` and `docs/screenshots/`. Exclude database and backup files, exports other than the synthetic test fixture, runtime configuration, and local review files. Run a secret scan and review the screenshots visually. An automated scan alone does not clear a release for publication.

Install the wheel in a new virtual environment and repeat the demo check. Extract the source archive to a separate directory and repeat the installer and helper checks there. Confirm the release version, changelog and tag agree before publishing. The commands above do not publish or tag anything.
