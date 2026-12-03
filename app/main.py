
from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from app.config import APP_NAME, SECRET_KEY, COOKIE_SECURE, LOG_LEVEL
from app.database import db
from app.auth import router as auth_router, get_current_user

from app.routes.analysis import router as analysis_router
from app.routes.assessment import router as assessment_router
from app.routes.interview import router as interview_router
from app.routes.history import router as history_router
from app.routes.report import router as report_router
from app.routes.workspace import router as workspace_router


# --------------------------------------------------
# APPLICATION INITIALIZATION
# --------------------------------------------------

import logging
logging.basicConfig(level=getattr(logging, LOG_LEVEL, logging.INFO), format="%(asctime)s %(levelname)s %(name)s: %(message)s")

app = FastAPI(title=APP_NAME)

# Session middleware
app.add_middleware(
    SessionMiddleware,
    secret_key=SECRET_KEY,
    same_site="lax",
    https_only=COOKIE_SECURE,
)


@app.middleware("http")
async def same_origin_write_guard(request: Request, call_next):
    """Reject cross-origin browser writes; SameSite=Lax is an additional layer.

    Headerless API/test clients remain supported. Browsers normally attach
    Origin or Referer to state-changing form/fetch requests.
    """
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        source = request.headers.get("origin") or request.headers.get("referer")
        if source:
            from urllib.parse import urlsplit
            parsed = urlsplit(source)
            host = request.headers.get("host", "").lower()
            source_host = (parsed.netloc or "").lower()
            if parsed.scheme not in {"http", "https"} or not source_host or source_host != host:
                return JSONResponse(status_code=403, content={"detail": "Cross-origin request rejected."})
    return await call_next(request)

# Static files
app.mount(
    "/static",
    StaticFiles(directory="app/static"),
    name="static",
)

# Jinja templates
templates = Jinja2Templates(directory="app/templates")


# --------------------------------------------------
# ROUTER REGISTRATION
# --------------------------------------------------

app.include_router(auth_router)
app.include_router(analysis_router)
app.include_router(assessment_router)
app.include_router(interview_router)
app.include_router(history_router)
app.include_router(report_router)
app.include_router(workspace_router)


# --------------------------------------------------
# PUBLIC LANDING PAGE
# --------------------------------------------------

@app.get("/")
def home(request: Request):

    # Validate the session against the database
    user = get_current_user(request)

    # Redirect only if a valid user is logged in
    if user:
        return RedirectResponse(
            url="/dashboard",
            status_code=303,
        )

    # Remove stale or invalid session data
    request.session.clear()

    # Show the public landing page
    return templates.TemplateResponse(
        request=request,
        name="landing.html",
        context={
            "request": request,
        },
    )


# --------------------------------------------------
# HEALTH CHECK
# --------------------------------------------------

@app.get("/health")
def health():

    from app.database import client

    try:
        client.admin.command("ping")

        return {
            "status": "ok",
            "database": "connected",
            "app": APP_NAME,
        }

    except Exception as exc:
        logging.getLogger(__name__).warning("Health check database ping failed: %s", type(exc).__name__)
        return JSONResponse(
            status_code=503,
            content={"status": "degraded", "database": "unavailable", "app": APP_NAME},
        )
