"""The standalone app: index + static files, security headers, Host allow-list, cross-origin write guard."""
import pytest
from fastapi.testclient import TestClient

from paycycle import web

BASE = "http://127.0.0.1:8780"
CSP = "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'"


@pytest.fixture()
def client(conn):
    return TestClient(web.create_app(extra_hosts=""), base_url=BASE)


def test_index_is_served_with_security_headers(client):
    r = client.get("/")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    assert 'id="view-budget-root"' in r.text
    for asset in ("/static/budget.css", "/static/app.css", "/static/budget.js", "/static/boot.js"):
        assert asset in r.text
    assert r.headers["content-security-policy"] == CSP
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert r.headers["x-frame-options"] == "DENY"


def test_index_has_no_inline_code_or_external_urls(client):
    html = client.get("/").text
    assert "<style" not in html and "style=" not in html and "onclick" not in html
    assert "<script>" not in html                      # every script has a src
    assert "http://" not in html and "https://" not in html


def test_static_files_served(client):
    for path, kind in (("/static/budget.js", "javascript"), ("/static/budget.css", "text/css"),
                       ("/static/app.css", "text/css"), ("/static/boot.js", "javascript")):
        r = client.get(path)
        assert r.status_code == 200 and kind in r.headers["content-type"], path
        assert r.headers["content-security-policy"] == CSP
    assert "window.budgetTab" in client.get("/static/budget.js").text
    assert client.get("/static/nope.js").status_code == 404
    assert client.get("/static/../web.py").status_code == 404


def test_app_css_defines_every_variable_budget_css_reads(client):
    import re
    used = set(re.findall(r"var\((--[a-z0-9-]+)", client.get("/static/budget.css").text))
    css = client.get("/static/budget.css").text + client.get("/static/app.css").text
    defined = set(re.findall(r"(--[a-z0-9-]+)\s*:", css)) | {"--c", "--h"}      # --c/--h are set from JS
    assert used - defined == set()


def test_api_works_and_is_not_cached(client):
    r = client.get("/api/budget/settings")
    assert r.status_code == 200 and r.json()["ok"] is True
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["content-security-policy"] == CSP


# ---------------------------------------------------------------- cross-origin write guard

def test_same_origin_write_is_allowed(client):
    r = client.post("/api/budget/groups", json={"name": "Food"}, headers={"Origin": BASE})
    assert r.status_code == 200 and r.json()["name"] == "Food"
    r = client.patch("/api/budget/settings", json={"cycle_start_day": 25}, headers={"Referer": BASE + "/#budget/overview"})
    assert r.status_code == 200 and r.json()["cycle_start_day"] == 25


def test_write_without_origin_or_referer_is_allowed(client):
    """curl and scripts send neither header; browsers always send Origin on these methods."""
    assert client.post("/api/budget/groups", json={"name": "Home"}).status_code == 200


@pytest.mark.parametrize("headers", [
    {"Origin": "http://evil.example"},
    {"Origin": "http://127.0.0.1:9999"},                 # same host, other port
    {"Origin": "http://localhost:8780"},                 # another name for the same machine is another origin
    {"Origin": "null"},
    {"Referer": "http://evil.example/page"},
    {"Origin": "http://evil.example", "Referer": BASE + "/"},   # Origin wins over Referer
])
@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_cross_origin_writes_are_refused(client, headers, method):
    r = client.request(method, "/api/budget/groups", json={"name": "X"}, headers=headers)
    assert r.status_code == 403
    assert r.json() == {"ok": False, "error": "cross-origin request refused"}
    assert r.headers["content-security-policy"] == CSP


def test_cross_origin_reads_are_not_blocked_by_the_guard(client):
    assert client.get("/api/budget/settings", headers={"Origin": "http://evil.example"}).status_code == 200


def test_refused_write_changes_nothing(client):
    client.post("/api/budget/groups", json={"name": "Sneaky"}, headers={"Origin": "http://evil.example"})
    assert client.get("/api/budget/catalog").json()["groups"] == []


# ---------------------------------------------------------------- Host allow-list

@pytest.mark.parametrize("host", ["localhost", "localhost:8780", "127.0.0.1", "127.0.0.1:8780", "[::1]:8780", "LOCALHOST"])
def test_loopback_hosts_allowed(client, host):
    assert client.get("/", headers={"Host": host}).status_code == 200


@pytest.mark.parametrize("host", ["evil.example", "evil.example:8780", "192.168.1.20:8780", "127.0.0.1.evil.example", ""])
def test_other_hosts_get_421(client, host):
    r = client.get("/api/budget/settings", headers={"Host": host})
    assert r.status_code == 421
    assert r.headers["x-frame-options"] == "DENY"


def test_allowed_hosts_from_env(conn, monkeypatch):
    monkeypatch.setenv("PAYCYCLE_ALLOWED_HOSTS", "budget.home.example, 192.168.1.20")
    c = TestClient(web.create_app(), base_url="http://budget.home.example")
    assert c.get("/").status_code == 200
    assert c.get("/", headers={"Host": "192.168.1.20:8780"}).status_code == 200
    assert c.get("/", headers={"Host": "other.example"}).status_code == 421
    origin = {"Origin": "http://budget.home.example"}
    assert c.post("/api/budget/groups", json={"name": "Food"}, headers=origin).status_code == 200
    assert c.post("/api/budget/groups", json={"name": "Fun"}, headers={"Origin": "http://localhost"}).status_code == 403


def test_same_origin_helper():
    assert web.same_origin("localhost:8780", "http://localhost:8780", None)
    assert web.same_origin("localhost", "http://localhost:80", None)
    assert web.same_origin("budget.example", "https://budget.example", None)      # TLS proxy in front
    assert not web.same_origin("budget.example", "https://budget.example:8443", None)
    assert web.same_origin("[::1]:8780", "http://[::1]:8780", None)
    assert not web.same_origin("localhost:8780", "http://localhost", None)
    assert not web.same_origin("localhost:8780", "file:///tmp/x.html", None)
    assert web.same_origin("localhost:8780", None, None)
