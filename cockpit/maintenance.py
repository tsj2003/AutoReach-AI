"""Optional web entrypoint for short schema upgrades. Opens no database.

Start by selecting cockpit.maintenance:app in place of asgi:app. Drain old
writers before starting the normal app. Keep webhook failures retryable.
"""
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse

from cockpit.dashboard import dashboard_response

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
_ROOT = Path(__file__).resolve().parent / "static" / "dashboard"
_RETRY = {"Retry-After": "30", "Cache-Control": "no-store"}
_NOTICE = """<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Workspace update · Attainly</title>
<style>body{font:1.1rem/1.55 system-ui;color:#252321;background:#fcfbf8;margin:12vh auto;
max-width:33rem;padding:1.5rem}h1{letter-spacing:-.04em;line-height:1.13}b,a{color:#a63b0a}
a{display:inline-block;padding:.6rem 0}</style>
<main><b>Attainly</b><h1>We’re updating your workspace.</h1>
<p>Campaign changes are paused. Try again in a moment. Keep any unsaved work open.</p>
<p>You can still compare opt-out files on this device without signing in.</p>
<a href="/app/agency.html">Open the agency handoff tool</a><br>
<a href="/app/handoff.html">Compare two exports</a></main></html>"""


@app.get("/healthz")
def liveness():
    return {"ok": True, "maintenance": True}


@app.get("/")
@app.get("/app")
@app.get("/app/{path:path}")
def public(request: Request, path: str = ""):
    if path in ("handoff.html", "agency.html"):
        return dashboard_response(request, _ROOT, path)
    return HTMLResponse(_NOTICE, status_code=503, headers=_RETRY)


@app.api_route("/{path:path}", methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
def paused():
    return JSONResponse({"ok": False, "detail": "Workspace update in progress. Please retry shortly."},
                        status_code=503, headers=_RETRY)
