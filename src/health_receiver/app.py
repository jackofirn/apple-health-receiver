"""The web service: two ways in for data, a dashboard, exports and a delete button. Everything needs the token."""
from __future__ import annotations

import hashlib
import hmac
import logging
import sqlite3
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import __version__, dashboard, export, puls, simple, store
from .config import Config
from .records import DEFAULT_USER, BadInput

HERE = Path(__file__).parent
COOKIE, COOKIE_DAYS = "ahr_session", 30
HEADERS = {
    "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
    "Content-Security-Policy": "default-src 'none'; style-src 'self'; script-src 'self'; img-src 'self' data:; "
                               "form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
}
log = logging.getLogger("health_receiver")


def create_app(cfg: Config) -> FastAPI:
    store.create(cfg.db)
    app = FastAPI(title="apple-health-receiver", docs_url=None, redoc_url=None, openapi_url=None)
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    templates = Jinja2Templates(directory=HERE / "templates")
    one_at_a_time = threading.Lock()        # unpacking takes memory, and SQLite has one writer anyway

    # ---- who may do what -------------------------------------------------------
    def bearer(request: Request) -> bool:
        kind, _, got = request.headers.get("authorization", "").partition(" ")
        return kind.lower() == "bearer" and hmac.compare_digest(got.strip().encode(), cfg.token.encode())

    def signature(until: str) -> str:
        return hmac.new(cfg.token.encode(), f"session {until}".encode(), hashlib.sha256).hexdigest()

    def signed_in(request: Request) -> bool:
        if cfg.demo:                        # nothing real to protect; `demo` only listens on this computer
            return True
        until, _, sig = request.cookies.get(COOKIE, "").partition(".")
        return hmac.compare_digest(sig.encode(), signature(until).encode()) and until.isdigit() and int(until) > time.time()

    def same_site(request: Request) -> bool:
        """A form on another website can't act here: browsers say where a POST comes from."""
        origin = request.headers.get("origin")
        return origin is None or urlsplit(origin).netloc == request.headers.get("host")

    def refuse(status: int, message: str) -> JSONResponse:
        extra = {"WWW-Authenticate": "Bearer"} if status == 401 else {"Retry-After": "30"} if status == 503 else {}
        return JSONResponse({"error": message}, status, headers=extra)

    async def body_of(request: Request, limit: int) -> bytes:
        declared = request.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > limit:
            raise puls.TooBig(f"the upload is over {limit >> 20} MB")
        body = bytearray()
        async for chunk in request.stream():
            body += chunk
            if len(body) > limit:
                raise puls.TooBig(f"the upload is over {limit >> 20} MB")
        return bytes(body)

    async def form_of(request: Request) -> dict[str, str]:
        try:
            pairs = parse_qs((await body_of(request, 8192)).decode("utf-8", "replace"), max_num_fields=10)
        except ValueError:
            return {}
        return {k: v[0] for k, v in pairs.items()}

    @app.middleware("http")
    async def headers(request: Request, call_next):
        response = await call_next(request)
        for k, v in HEADERS.items():
            response.headers.setdefault(k, v)
        return response

    # ---- data in ---------------------------------------------------------------
    async def receive(request: Request, reader) -> Response:
        """Checks the token before reading anything; answers 4xx only for bad input, since the app doesn't retry those,
        and 503 for trouble here, which it does."""
        if not bearer(request):
            return refuse(401, "wrong or missing token")
        if request.headers.get("x-puls-protocol", "1") != "1":
            return JSONResponse(puls.UNSUPPORTED, 400)
        try:
            user = puls.user_id(request.headers.get("x-user-id"), DEFAULT_USER)
            body = await body_of(request, cfg.max_body)
            result = await run_in_threadpool(_store, body, request.headers.get("content-encoding", ""), user, reader)
        except puls.TooBig as e:
            return refuse(413, str(e))
        except puls.Unsupported:
            return JSONResponse(puls.UNSUPPORTED, 400)
        except BadInput as e:
            log.warning("upload refused: %s", e)
            return refuse(400, str(e))
        except sqlite3.Error as e:
            log.error("upload not stored, the sender should retry: %s", type(e).__name__)
            return refuse(503, "couldn't store that just now, try again")
        log.info("upload stored: %d new, %d already here, %d deleted, %d totals, %d ignored", result["accepted"],
                 result["duplicates"], result["deleted"], result["aggregateSamples"], result["ignored"])
        return JSONResponse(result)

    def _store(body: bytes, encoding: str, user: str, reader) -> dict:
        with one_at_a_time, store.opened(cfg.db) as con:
            return store.save(con, reader(puls.unpack(body, encoding, cfg.max_unzipped), user))

    @app.post("/v1/batches")
    async def batches(request: Request):
        return await receive(request, lambda raw, user: puls.read(raw, user, cfg.timezone))

    @app.post("/v1/records")
    async def records(request: Request):
        return await receive(request, lambda raw, user: simple.read(puls.parse_json(raw, "the body"), user, cfg.timezone))

    @app.get("/v1/capabilities")
    def capabilities(request: Request):
        if not bearer(request):
            return refuse(401, "wrong or missing token")
        return {**puls.CAPABILITIES, "version": __version__}

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    # ---- the dashboard ---------------------------------------------------------
    @app.get("/", response_class=HTMLResponse)
    def home(request: Request, user: str = "", days: str = "14", note: str = ""):
        if not signed_in(request):
            return RedirectResponse("/login", 303)
        with store.opened(cfg.db) as con:
            view = dashboard.build(con, cfg, user, int(days) if days in ("14", "30", "90") else 14)
        return templates.TemplateResponse(request, "dashboard.html", {
            **view, "note": {"deleted": "Everything was deleted.", "typed": "Nothing was deleted: type DELETE to confirm."
                             }.get(note), "kinds": export.KINDS, "origin": str(request.base_url).rstrip("/")})

    @app.get("/login", response_class=HTMLResponse)
    def login_page(request: Request):
        return templates.TemplateResponse(request, "login.html", {"wrong": False})

    @app.post("/login")
    async def login(request: Request):
        given = (await form_of(request)).get("token", "").strip() if same_site(request) else ""
        if not hmac.compare_digest(given.encode(), cfg.token.encode()):
            return templates.TemplateResponse(request, "login.html", {"wrong": True}, status_code=401)
        until = str(int(time.time()) + COOKIE_DAYS * 86400)
        response = RedirectResponse("/", 303)
        response.set_cookie(COOKIE, f"{until}.{signature(until)}", max_age=COOKIE_DAYS * 86400, httponly=True,
                            samesite="strict", secure=request.url.scheme == "https")
        return response

    @app.post("/logout")
    async def logout(request: Request):
        response = RedirectResponse("/login", 303)
        if same_site(request):
            response.delete_cookie(COOKIE)
        return response

    @app.post("/delete-all")
    async def delete_all(request: Request):
        if not signed_in(request) or not same_site(request):
            return refuse(403, "sign in on this page first")
        if (await form_of(request)).get("confirm", "").strip() != "DELETE":
            return RedirectResponse("/?" + urlencode({"note": "typed"}), 303)
        try:
            await run_in_threadpool(_erase)
        except sqlite3.Error as e:
            log.error("delete-all failed: %s", type(e).__name__)
            return refuse(503, "the database is busy, try again")
        log.info("everything was deleted")
        return RedirectResponse("/?" + urlencode({"note": "deleted"}), 303)

    def _erase() -> None:
        with one_at_a_time, store.opened(cfg.db) as con:
            store.delete_all(con)

    @app.get("/export/{name}")
    def download(request: Request, name: str, user: str = ""):
        if not (signed_in(request) or bearer(request)):
            return refuse(401, "sign in or send the token")
        kind, _, fmt = name.rpartition(".")
        if kind not in export.KINDS or fmt not in ("csv", "json"):
            return refuse(404, "there is no such export")
        with store.opened(cfg.db) as con:
            people = [p["id"] for p in store.users(con)]
        who = user.lower() if user else (people[0] if people else DEFAULT_USER)
        return StreamingResponse(export.stream(cfg.db, who, kind, fmt),
                                 media_type="text/csv; charset=utf-8" if fmt == "csv" else "application/json",
                                 headers={"Content-Disposition": f'attachment; filename="health-{kind}-{export.today()}.{fmt}"'})

    return app
