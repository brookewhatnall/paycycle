"""/api/budget/* JSON API. The host app supplies auth and the cross-origin write guard (see paycycle.web for the standalone app).

Errors: {"ok": false, "error": "message"} with 400 (ValueError/TypeError), 404 (LookupError), 422 (RevolutFormatError).
Successful dict results are returned as {"ok": true, ...}. One SQLite connection per request.
"""
import base64
import binascii
from datetime import date

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from . import catalog, db, digest as digest_mod, goals, importer, recurring, reports, rules
from .revolut import RevolutFormatError

router = APIRouter(prefix="/api/budget")

MAX_LOGO_DATA_URL = 400_000          # base64 of 256 KB is ~350 KB
MAX_NOTE = 200


def _err(status: int, msg: str) -> JSONResponse:
    return JSONResponse({"ok": False, "error": msg}, status_code=status)


def _run(fn):
    conn = db.connect()
    try:
        out = fn(conn)
        return out if isinstance(out, Response) else JSONResponse({"ok": True, **out} if isinstance(out, dict) else out)
    except RevolutFormatError as e:
        return _err(422, str(e))
    except (ValueError, TypeError) as e:
        return _err(400, str(e))
    except LookupError as e:
        return _err(404, str(e).strip("'\""))
    finally:
        conn.close()


async def _body(request: Request) -> dict:
    try:
        b = await request.json()
    except Exception:
        raise ValueError("expected a JSON body") from None
    if not isinstance(b, dict):
        raise ValueError("expected a JSON object")
    return b


async def _with_body(request: Request, fn):
    """Parse the JSON body, then run fn(conn, body) with the standard error mapping."""
    try:
        b = await _body(request)
    except ValueError as e:
        return _err(400, str(e))
    return _run(lambda c: fn(c, b))


def _date(s: str | None) -> date | None:
    if not s:
        return None
    try:
        return date.fromisoformat(s)
    except ValueError:
        raise ValueError(f"not a date: {s!r} (use YYYY-MM-DD)") from None


def _int(s: str | None, name: str, default: int | None = None) -> int | None:
    if s is None or s == "":
        return default
    try:
        return int(s)
    except ValueError:
        raise ValueError(f"{name} must be a whole number") from None


def _bool(v, name: str, default: bool) -> bool:
    if v is None:
        return default
    if not isinstance(v, bool):
        raise ValueError(f"{name} must be true or false")
    return v


def _rows(x) -> dict:
    return {"rows": x}


# ---------------------------------------------------------------- overview / reports

@router.get("/summary")
def summary(cycle: str | None = None):
    return _run(lambda c: reports.summary(c, _date(cycle), today=date.today()))


@router.get("/trends")
def trends(n: str | None = None, category: str | None = None, group: str | None = None):
    return _run(lambda c: reports.trends(c, _int(n, "n", 6), category_id=_int(category, "category"),
                                         group_id=_int(group, "group"), today=date.today()))


@router.get("/digest")
def digest():
    return _run(lambda c: {"text": digest_mod.digest(c, date.today())})


# ---------------------------------------------------------------- transactions

@router.get("/transactions")
def list_transactions(cycle: str | None = None, q: str = "", category: str | None = None, uncategorized: str | None = None,
                      day: str | None = None, limit: str | None = None, offset: str | None = None):
    def go(c):
        lim = _int(limit, "limit", 100)
        if not 1 <= lim <= 200:
            raise ValueError("limit must be 1-200")
        off = _int(offset, "offset", 0)
        if off < 0:
            raise ValueError("offset must be 0 or more")
        return reports.transactions(c, cycle=_date(cycle), q=q[:100], category_id=_int(category, "category"),
                                    uncategorized=uncategorized in ("1", "true"), day=_date(day), limit=lim, offset=off)
    return _run(go)


@router.patch("/transactions/{tid}")
async def patch_transaction(tid: str, request: Request):
    def go(c, b):
        if "category_id" not in b and "note" not in b:
            raise ValueError("send category_id and/or note")
        if not c.execute("SELECT 1 FROM transactions WHERE id = ?", (tid,)).fetchone():
            raise LookupError("no such transaction")
        out: dict = {"id": tid}
        if "note" in b:
            note = b["note"]
            if not isinstance(note, str) or len(note.strip()) > MAX_NOTE:
                raise ValueError("note must be text of at most 200 characters")
        remember = _bool(b.get("remember"), "remember", True)
        if "category_id" in b:
            out.update(rules.set_category(c, tid, b["category_id"], remember=remember))
        if "note" in b:
            c.execute("UPDATE transactions SET note = ? WHERE id = ?", (b["note"].strip(), tid))
            out["note"] = b["note"].strip()
        return out
    return await _with_body(request, go)


@router.post("/transactions/bulk")
async def bulk(request: Request):
    return await _with_body(request, lambda c, b: rules.set_category_bulk(
        c, b.get("ids"), b.get("category_id"), remember=_bool(b.get("remember"), "remember", False)))


@router.put("/transactions/{tid}/split")
async def put_split(tid: str, request: Request):
    def go(c, b):
        lines = b.get("lines")
        if not isinstance(lines, list):
            raise ValueError("lines must be a list")
        return rules.set_split(c, tid, lines, remember=_bool(b.get("remember"), "remember", True))
    return await _with_body(request, go)


@router.delete("/transactions/{tid}/split")
def delete_split(tid: str):
    return _run(lambda c: rules.set_split(c, tid, [], remember=True))


# ---------------------------------------------------------------- review queue / import

@router.get("/review")
def review():
    return _run(lambda c: _rows(reports.review_queue(c)))


@router.post("/review")
async def file_review(request: Request):
    def go(c, b):
        key = b.get("merchant_key")
        if not isinstance(key, str) or not key.strip():
            raise ValueError("merchant_key is required")
        return rules.file_merchant(c, key, b.get("category_id"))
    return await _with_body(request, go)


@router.post("/import")
async def import_csv(request: Request):
    try:
        b = await _body(request)
    except ValueError as e:
        return _err(400, str(e))
    text, name = b.get("text"), str(b.get("filename") or "statement.csv")
    if not isinstance(text, str) or not text.strip():
        return _err(400, "the file is empty")
    return _run(lambda c: importer.import_csv(c, text, name, "tab", today=date.today()))


@router.get("/imports")
def imports():
    return _run(lambda c: _rows(importer.list_imports(c)))


# ---------------------------------------------------------------- catalog

@router.get("/catalog")
def get_catalog(archived: str | None = None):
    return _run(lambda c: catalog.list_tree(c, include_archived=archived in ("1", "true")))


@router.post("/groups")
async def create_group(request: Request):
    return await _with_body(request, catalog.create_group)


@router.patch("/groups/{gid}")
async def update_group(gid: int, request: Request):
    return await _with_body(request, lambda c, b: catalog.update_group(c, gid, b))


@router.post("/groups/{gid}/archive")
def archive_group(gid: int):
    return _run(lambda c: catalog.archive_group(c, gid))


@router.post("/groups/{gid}/move")
async def move_group(gid: int, request: Request):
    return await _with_body(request, lambda c, b: catalog.move(c, "groups", gid, b.get("direction")))


@router.post("/categories")
async def create_category(request: Request):
    return await _with_body(request, catalog.create_category)


@router.patch("/categories/{cid}")
async def update_category(cid: int, request: Request):
    return await _with_body(request, lambda c, b: catalog.update_category(c, cid, b))


@router.post("/categories/{cid}/archive")
def archive_category(cid: int):
    return _run(lambda c: catalog.archive_category(c, cid))


@router.post("/categories/{cid}/move")
async def move_category(cid: int, request: Request):
    return await _with_body(request, lambda c, b: catalog.move(c, "categories", cid, b.get("direction")))


@router.post("/categories/{cid}/merge")
async def merge_category(cid: int, request: Request):
    def go(c, b):
        into = b.get("into")
        if isinstance(into, bool) or not isinstance(into, int):
            raise ValueError("into must be a category id")
        return catalog.merge_category(c, cid, into)
    return await _with_body(request, go)


@router.get("/categories/{cid}/logo")
def logo(cid: int):
    def go(c):
        got = catalog.get_logo(c, cid)
        if not got:
            raise LookupError("no logo")
        data, mime = got
        return Response(data, media_type=mime, headers={"Cache-Control": "private, max-age=300",
                                                         "X-Content-Type-Options": "nosniff",
                                                         "Cross-Origin-Resource-Policy": "same-origin"})
    return _run(go)


@router.put("/categories/{cid}/logo")
async def put_logo(cid: int, request: Request):
    def go(c, b):                                    # {"data_url": "data:image/png;base64,...."}
        url = b.get("data_url")
        if not isinstance(url, str) or not url or len(url) > MAX_LOGO_DATA_URL:
            raise ValueError("the logo must be a PNG, JPEG or WebP image of 256 KB or less")
        try:
            data = base64.b64decode(url.split(",", 1)[-1], validate=True)
        except (binascii.Error, ValueError):
            raise ValueError("not a valid image") from None
        return catalog.set_logo(c, cid, data)
    return await _with_body(request, go)


@router.delete("/categories/{cid}/logo")
def delete_logo(cid: int):
    return _run(lambda c: catalog.clear_logo(c, cid))


# ---------------------------------------------------------------- plan

def _plan_payload(c, cs: date) -> dict:
    p = catalog.get_plan(c, cs)
    return {"cycle": p["cycle"], "income_cents": p["income_cents"],
            "items": {str(k): v for k, v in p["items"].items()},
            "available": {str(k): v for k, v in reports.budgets(c, cs).items()}}


@router.get("/plan")
def get_plan(cycle: str | None = None):
    return _run(lambda c: _plan_payload(c, reports.resolve_cycle(c, _date(cycle), date.today())))


@router.put("/plan")
async def put_plan(request: Request):
    def go(c, b):
        cs = catalog.parse_cycle(c, b.get("cycle"))
        catalog.set_plan(c, cs, b.get("items", []), income_cents=b.get("income_cents"))
        return _plan_payload(c, cs)
    return await _with_body(request, go)


# ---------------------------------------------------------------- rules

@router.get("/rules")
def list_rules():
    return _run(lambda c: _rows(rules.list_rules(c)))


@router.post("/rules")
async def add_rule(request: Request):
    def go(c, b):
        with db.tx(c):
            rid = rules.upsert_rule(c, b.get("match_type"), b.get("pattern"), b.get("category_id"), "user")
            n = rules.apply(c)
        return {"id": rid, "filed": n}
    return await _with_body(request, go)


@router.delete("/rules/{rid}")
def delete_rule(rid: int):
    return _run(lambda c: {"id": rid, "refiled": rules.delete_rule(c, rid)})


# ---------------------------------------------------------------- recurring

@router.get("/recurring")
def list_recurring():
    return _run(recurring.list_all)


@router.patch("/recurring/{key}")
async def patch_recurring(key: str, request: Request):
    return await _with_body(request, lambda c, b: recurring.update(c, key, b))


@router.post("/recurring/track")
async def track_recurring(request: Request):
    def go(c, b):
        tid = b.get("transaction_id")
        if not isinstance(tid, str):
            raise ValueError("transaction_id is required")
        return recurring.track(c, tid, b.get("cadence_days"), b.get("kind", "bill"))
    return await _with_body(request, go)


# ---------------------------------------------------------------- goals / products

@router.get("/goals")
def list_goals(archived: str | None = None):
    return _run(lambda c: _rows(goals.list_goals(c, date.today(), include_archived=archived in ("1", "true"))))


@router.post("/goals")
async def create_goal(request: Request):
    return await _with_body(request, lambda c, b: goals.create_goal(c, b, today=date.today()))


@router.patch("/goals/{gid}")
async def update_goal(gid: int, request: Request):
    return await _with_body(request, lambda c, b: goals.update_goal(c, gid, b, today=date.today()))


@router.post("/goals/{gid}/archive")
def archive_goal(gid: int):
    return _run(lambda c: goals.archive_goal(c, gid, today=date.today()))


@router.get("/products")
def products():
    return _run(lambda c: _rows(goals.products(c)))


# ---------------------------------------------------------------- settings

def _settings(c) -> dict:
    return {"cycle_start_day": int(db.get_meta(c, "cycle_start_day") or 10),
            "default_income_cents": int(db.get_meta(c, "default_income_cents") or 0),
            "counted_products": ",".join(db.counted_products(c))}


@router.get("/settings")
def get_settings():
    return _run(_settings)


@router.patch("/settings")
async def patch_settings(request: Request):
    def go(c, b):
        sets = {}
        if "cycle_start_day" in b:
            v = b["cycle_start_day"]
            if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= 28:
                raise ValueError("cycle_start_day must be 1-28")
            sets["cycle_start_day"] = str(v)
        if "default_income_cents" in b:
            sets["default_income_cents"] = str(catalog.cents(b["default_income_cents"], "default_income_cents"))
        if "counted_products" in b:
            v = b["counted_products"]
            parts = [p.strip() for p in v.split(",")] if isinstance(v, str) else []
            parts = [p for p in parts if p]
            if not parts or any(len(p) > 40 for p in parts) or len(parts) > 10:
                raise ValueError("counted_products must be a comma-separated list of product names")
            sets["counted_products"] = ",".join(dict.fromkeys(parts))
        if not sets:
            raise ValueError("nothing to change")
        with db.tx(c):
            for k, v in sets.items():
                db.set_meta(c, k, v)
        return _settings(c)
    return await _with_body(request, go)
