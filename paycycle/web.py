"""Standalone web app: the /api/budget router, the static frontend, and the guards a host app would normally supply.

There is no login. The guards below stop other websites from using your browser to reach the app (DNS rebinding and
cross-site requests); they do not stop someone who can reach the port directly. Run it on localhost, or behind your
own auth or VPN.

    uvicorn paycycle.web:app --host 127.0.0.1 --port 8780     # or: paycycle serve
"""
import os
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .api import router

STATIC = Path(__file__).resolve().parent / "static"
LOCAL_HOSTS = ("localhost", "127.0.0.1", "[::1]", "::1")
UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
}
DEFAULT_PORTS = {"http": "80", "https": "443"}


def allowed_hosts(extra: str | None = None) -> set[str]:
    """Hostnames (no port) the app answers to: loopback names plus the comma list in $PAYCYCLE_ALLOWED_HOSTS."""
    raw = os.environ.get("PAYCYCLE_ALLOWED_HOSTS", "") if extra is None else extra
    hosts: set[str] = {h.lower() for h in LOCAL_HOSTS}
    hosts |= {h.strip().lower() for h in raw.split(",") if h.strip()}
    return hosts


def _split_host(value: str) -> tuple[str, str]:
    """'Example.org:8780' -> ('example.org', '8780'); '[::1]:8780' -> ('[::1]', '8780'). Port '' when absent."""
    v = value.strip().lower()
    if v.startswith("["):
        end = v.find("]")
        if end < 0:
            return v, ""
        return v[:end + 1], v[end + 2:] if v[end + 1:end + 2] == ":" else ""
    if v.count(":") == 1:
        h, p = v.split(":")
        return h, p
    return v, ""


def _strip_default(host: str, port: str, scheme: str) -> tuple[str, str]:
    return host, "" if port == DEFAULT_PORTS.get(scheme) else port


def same_origin(host_header: str, origin: str | None, referer: str | None) -> bool:
    """True when the request has no Origin/Referer (not a browser), or the first one present names the Host header's
    host and port. The scheme is not compared: a TLS proxy in front sees https origins on a plain-http backend, and no
    other site can serve pages from this host and port while the app holds it."""
    src = origin if origin is not None else referer
    if src is None:
        return True
    try:
        u = urlsplit(src.strip())
    except ValueError:
        return False
    if u.scheme not in DEFAULT_PORTS or not u.netloc:          # "null", file://, junk
        return False
    want = _strip_default(*_split_host(host_header), u.scheme)
    got = _strip_default(*_split_host(u.netloc.rsplit("@", 1)[-1]), u.scheme)
    return bool(want[0]) and got == want


def create_app(extra_hosts: str | None = None, *, demo_mode: bool = False) -> FastAPI:
    hosts = allowed_hosts(extra_hosts)
    app = FastAPI(title="Paycycle", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def guard(request, call_next):
        host_header = request.headers.get("host", "")
        if _split_host(host_header)[0] not in hosts:
            resp = JSONResponse({"ok": False, "error": "unknown host; add it to PAYCYCLE_ALLOWED_HOSTS"}, status_code=421)
        elif request.method in UNSAFE and not same_origin(host_header, request.headers.get("origin"),
                                                          request.headers.get("referer")):
            resp = JSONResponse({"ok": False, "error": "cross-origin request refused"}, status_code=403)
        elif demo_mode and request.method == "POST" and request.url.path.rstrip("/") == "/api/budget/import":
            resp = JSONResponse({"ok": False, "error": "Statement imports are disabled in the demo."}, status_code=403)
        else:
            resp = await call_next(request)
            if request.url.path.startswith("/api/"):
                resp.headers.setdefault("Cache-Control", "no-store")
        for k, v in SECURITY_HEADERS.items():
            resp.headers[k] = v
        return resp

    app.include_router(router)

    @app.get("/", include_in_schema=False)
    def index():
        path = STATIC / "index.html"
        headers = {"Cache-Control": "no-cache"}
        if demo_mode:
            page = path.read_text(encoding="utf-8").replace('data-demo="false"', 'data-demo="true"')
            page = page.replace('class="pc-note">Runs on this computer',
                                'class="pc-note pc-note-demo">Demo · fictional data')
            return HTMLResponse(page, headers=headers)
        return FileResponse(path, media_type="text/html", headers=headers)

    @app.get("/healthz", include_in_schema=False)
    def healthz():
        return {"ok": True, "version": __version__}

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


app = create_app()
