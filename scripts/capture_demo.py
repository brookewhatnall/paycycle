"""Capture the public UI and smoke-test its demo using the installed CLI."""
import argparse
import os
from pathlib import Path
import signal
import socket
import subprocess
import tempfile
import time
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener

from playwright.sync_api import expect, sync_playwright


SCREENS = (
    ("overview-desktop", "Overview", "Budget left before payday"),
    ("transactions-split", "Transactions", "Housemate payback"),
    ("review", "Review", "Kiosk 24"),
    ("categories", "Categories", "Budget for this cycle"),
    ("recurring", "Recurring", "Regular payments"),
    ("goals", "Goals", "Rainy-day fund"),
    ("import-demo", "Import", "Statement imports are disabled in the demo."),
)


def capture(origin, output):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=os.getenv("PAYCYCLE_CHROMIUM"))
        outside, errors = [], []
        for mobile in (False, True):
            width, height = (390, 844) if mobile else (1440, 1000)
            context = browser.new_context(viewport={"width": width, "height": height}, device_scale_factor=1,
                                          is_mobile=mobile, has_touch=mobile, locale="en-GB", service_workers="block")

            def local_only(route):
                url = route.request.url
                if url.startswith(f"{origin}/"):
                    route.continue_()
                else:
                    outside.append(url)
                    route.abort()

            context.route("**/*", local_only)
            page = context.new_page()
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(origin)
            expect(page.get_by_text("Demo · fictional data", exact=True)).to_be_visible()
            panels = (("overview-phone", "Overview", "Budget left before payday"),) if mobile else SCREENS
            for name, tab, text in panels:
                button = page.get_by_role("tab", name=tab, exact=(tab != "Review"))
                if tab != "Overview":
                    button.click()
                expect(button).to_have_attribute("aria-selected", "true")
                panel = page.get_by_role("tabpanel")
                if name == "transactions-split":
                    panel.get_by_role("searchbox", name="Search payments").fill("Housemate payback")
                    # The search reload is debounced. Wait for the filtered list before opening a split.
                    expect(panel.locator(".bt-txday")).to_have_count(1)
                expect(panel.get_by_text(text, exact=False).first).to_be_visible()
                if name == "transactions-split":
                    split = panel.locator(".bt-pill-split").first
                    split.click()
                    expect(split).to_have_attribute("aria-expanded", "true")
                    expect(panel.get_by_text("shared shopping", exact=True).first).to_be_visible()
                if tab == "Import":
                    expect(panel.locator('input[type="file"]')).to_have_count(0)
                    expect(panel.get_by_role("link", name="Import instructions")).to_have_attribute(
                        "href", "https://github.com/brookewhatnall/paycycle#import-your-statement")
                    expect(panel.get_by_text("paycycle import FILE", exact=True)).to_be_visible()
                if tab == "Overview":
                    totals = page.request.get(f"{origin}/api/budget/summary").json()["totals"]
                    def eur(cents):
                        return f"€{cents / 100:,.2f}" if cents % 100 else f"€{cents // 100:,}"

                    assert totals["spent"] == totals["spent_budgeted"] + totals["spent_unbudgeted"]
                    budget_line = f"Budgeted categories: {eur(totals['spent_budgeted'])} spent of {eur(totals['budgeted'])} available"
                    total_line = f"{eur(totals['spent'])} total spent, including {eur(totals['spent_unbudgeted'])} outside budgets."
                    expect(panel.get_by_text(budget_line, exact=False)).to_be_visible()
                    expect(panel.get_by_text(total_line, exact=True)).to_be_visible()
                    used = int(100 * totals["spent_budgeted"] / totals["budgeted"] + 0.5)
                    expect(panel.get_by_text(f"{used}% of budget used", exact=True)).to_be_visible()
                    expect(panel.get_by_text("not a bank balance", exact=False)).to_be_visible()
                expect(panel.locator(".bt-error")).to_have_count(0)
                page.evaluate("document.fonts.ready")
                assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth"), name
                page.evaluate("window.scrollTo(0, 0)")
                page.screenshot(path=output / f"{name}.png", animations="disabled")
                print(f"Captured {name}.png ({width}×{height})")
            context.close()
        browser.close()
        assert not outside, f"Unexpected requests outside the demo origin: {outside}"
        assert not errors, f"Browser errors: {errors}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--paycycle", type=Path, required=True, help="Installed Paycycle executable")
    parser.add_argument("--output", type=Path, required=True, help="Folder for the eight PNGs")
    args = parser.parse_args()
    executable = args.paycycle.resolve(strict=True)
    args.output.mkdir(parents=True, exist_ok=True)
    opener = build_opener(ProxyHandler({}))
    with tempfile.TemporaryDirectory(prefix="paycycle-capture-") as temp:
        directory = Path(temp)
        forbidden = directory / "ignore-this.db"
        forbidden.write_text("Synthetic isolation marker. This is not a database.", encoding="utf-8")
        before = forbidden.read_bytes()
        env = dict(os.environ, HOME=temp, XDG_DATA_HOME=temp, TMPDIR=temp, TEMP=temp, TMP=temp,
                   PAYCYCLE_DB=str(forbidden), PAYCYCLE_HOST="0.0.0.0", PAYCYCLE_PORT="not-a-port",
                   PAYCYCLE_ALLOWED_HOSTS="wrong.example")
        for key in ("PYTHONPATH", "PYTHONHOME"):
            env.pop(key, None)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        origin = f"http://127.0.0.1:{port}"
        process = subprocess.Popen([str(executable), "serve-demo", "--port", str(port)], cwd=temp, env=env)
        try:
            until = time.monotonic() + 15
            while True:
                if process.poll() is not None or time.monotonic() >= until:
                    raise RuntimeError("The installed demo did not start")
                try:
                    with opener.open(origin, timeout=1) as response:
                        if 'data-demo="true"' in response.read().decode():
                            break
                except URLError:
                    pass
                time.sleep(0.1)
            assert len(list(directory.glob("paycycle-demo-*/demo.db"))) == 1
            capture(origin, args.output)
        finally:
            if process.poll() is None:
                process.send_signal(signal.SIGINT)
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
                    raise
        assert forbidden.read_bytes() == before
        assert list(directory.iterdir()) == [forbidden], "Demo left files behind or used the configured budget"
        print("Demo isolation, shutdown cleanup, local requests and browser checks passed.")


if __name__ == "__main__":
    main()
