
from bson import ObjectId
import logging
from email_validator import validate_email, EmailNotValidError
from fastapi import APIRouter, Request, Form
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from pwdlib import PasswordHash
from pymongo.errors import DuplicateKeyError, PyMongoError
import secrets
import httpx
from app.config import GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, GOOGLE_REDIRECT_URI, PUBLIC_BASE_URL

from app.database import db

router = APIRouter()
templates = Jinja2Templates(directory="app/templates")
password_hash = PasswordHash.recommended()

users = db["users"]

def ensure_user_index():
    """Create the uniqueness index lazily so the public site can start offline."""
    users.create_index("email", unique=True)


def get_current_user(request: Request):
    """Return the logged-in user, or None if the session is invalid."""
    user_id = request.session.get("user_id")

    if not user_id:
        return None

    try:
        return users.find_one({"_id": ObjectId(user_id)})
    except Exception:
        return None


def render_profile(request, user, error=None, success=None, status_code=200):
    """Render the profile settings page with feedback messages."""
    return templates.TemplateResponse(
        request=request,
        name="profile.html",
        context={
            "request": request,
            "user": user,
            "error": error,
            "success": success,
        },
        status_code=status_code,
    )


@router.get("/register")
def register_page(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="register.html",
        context={"request": request, "error": None},
    )


@router.post("/register")
def register_user(
    request: Request,
    name: str = Form(...),
    email: str = Form(...),
    password: str = Form(...),
    confirm_password: str = Form(...),
):
    name = name.strip()
    email = email.strip().lower()

    if not name or len(name) > 100:
        return templates.TemplateResponse(
            request=request,
            name="register.html",
            context={
                "request": request,
                "error": "Please enter a name of up to 100 characters.",
            },
            status_code=400,
        )

    try:
        email = validate_email(
            email, check_deliverability=False
        ).normalized
    except EmailNotValidError:
        return templates.TemplateResponse(
            request=request,
            name="register.html",
            context={
                "request": request,
                "error": "Please enter a valid email address.",
            },
            status_code=400,
        )

    if len(password) < 8:
        return templates.TemplateResponse(
            request=request,
            name="register.html",
            context={
                "request": request,
                "error": "Password must contain at least 8 characters.",
            },
            status_code=400,
        )

    if password != confirm_password:
        return templates.TemplateResponse(
            request=request,
            name="register.html",
            context={
                "request": request,
                "error": "The passwords do not match.",
            },
            status_code=400,
        )

    try:
        ensure_user_index()
    except PyMongoError:
        return templates.TemplateResponse(
            request=request,
            name="register.html",
            context={"request": request, "error": "The database is unavailable. Start MongoDB or check MONGODB_URI, then try again."},
            status_code=503,
        )

    user = {
        "name": name,
        "email": email,
        "password_hash": password_hash.hash(password),
    }

    try:
        result = users.insert_one(user)
    except DuplicateKeyError:
        return templates.TemplateResponse(
            request=request,
            name="register.html",
            context={
                "request": request,
                "error": "An account with this email already exists.",
            },
            status_code=400,
        )
    except PyMongoError:
        return templates.TemplateResponse(
            request=request,
            name="register.html",
            context={"request": request, "error": "The database is unavailable. Start MongoDB or check MONGODB_URI, then try again."},
            status_code=503,
        )

    request.session.clear()
    request.session["user_id"] = str(result.inserted_id)

    return RedirectResponse(url="/", status_code=303)


@router.get("/login")
def login_page(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={"request": request, "error": None},
    )


@router.post("/login")
def login_user(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
):
    email = email.strip().lower()
    try:
        user = users.find_one({"email": email})
    except PyMongoError:
        return templates.TemplateResponse(
            request=request,
            name="login.html",
            context={"request": request, "error": "The database is unavailable. Check your MongoDB connection and try again."},
            status_code=503,
        )

    if not user or not password_hash.verify(
        password, user.get("password_hash", "")
    ):
        return templates.TemplateResponse(
            request=request,
            name="login.html",
            context={
                "request": request,
                "error": "Incorrect email or password.",
            },
            status_code=400,
        )

    request.session.clear()
    request.session["user_id"] = str(user["_id"])

    return RedirectResponse(url="/", status_code=303)


@router.post("/logout")
def logout_user(request: Request):
    request.session.clear()
    return RedirectResponse(url="/", status_code=303)


@router.get("/profile")
def profile_page(request: Request):
    user = get_current_user(request)

    if not user:
        return RedirectResponse(url="/login", status_code=303)

    return render_profile(request, user)


@router.post("/profile")
def update_profile(
    request: Request,
    action: str = Form(...),
    name: str = Form(""),
    current_password: str = Form(""),
    new_password: str = Form(""),
    confirm_password: str = Form(""),
):
    user = get_current_user(request)

    if not user:
        return RedirectResponse(url="/login", status_code=303)

    if action == "update_name":
        name = name.strip()

        if not name:
            return render_profile(
                request, user, error="Name cannot be empty.", status_code=400
            )

        if len(name) > 100:
            return render_profile(
                request,
                user,
                error="Name must be 100 characters or fewer.",
                status_code=400,
            )

        users.update_one(
            {"_id": user["_id"]},
            {"$set": {"name": name}},
        )

        updated_user = users.find_one({"_id": user["_id"]})
        return render_profile(
            request, updated_user, success="Your name has been updated."
        )

    if action == "change_password":
        if not current_password or not password_hash.verify(
            current_password, user.get("password_hash", "")
        ):
            return render_profile(
                request,
                user,
                error="Your current password is incorrect.",
                status_code=400,
            )

        if len(new_password) < 8:
            return render_profile(
                request,
                user,
                error="Your new password must contain at least 8 characters.",
                status_code=400,
            )

        if new_password != confirm_password:
            return render_profile(
                request,
                user,
                error="The new passwords do not match.",
                status_code=400,
            )

        if new_password == current_password:
            return render_profile(
                request,
                user,
                error="Your new password must differ from your current password.",
                status_code=400,
            )

        users.update_one(
            {"_id": user["_id"]},
            {"$set": {"password_hash": password_hash.hash(new_password)}},
        )

        updated_user = users.find_one({"_id": user["_id"]})
        return render_profile(
            request, updated_user, success="Your password has been changed."
        )

    return render_profile(
        request,
        user,
        error="Invalid profile action.",
        status_code=400,
    )


@router.get("/auth/google")
async def google_login(request: Request):
    """Start Google OAuth 2.0 authorization-code flow."""
    if not (GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET):
        return RedirectResponse("/login?google=not_configured", status_code=303)
    redirect_uri = GOOGLE_REDIRECT_URI or (PUBLIC_BASE_URL + "/auth/google/callback" if PUBLIC_BASE_URL else str(request.url_for("google_callback")))
    state = secrets.token_urlsafe(32)
    request.session["google_oauth_state"] = state
    params = {"client_id": GOOGLE_CLIENT_ID, "redirect_uri": redirect_uri, "response_type": "code", "scope": "openid email profile", "state": state, "prompt": "select_account"}
    from urllib.parse import urlencode
    return RedirectResponse("https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(params), status_code=302)

@router.get("/auth/google/callback", name="google_callback")
async def google_callback(request: Request, code: str = "", state: str = "", error: str = ""):
    expected = request.session.pop("google_oauth_state", None)
    if error or not code or not expected or not secrets.compare_digest(state, expected):
        return RedirectResponse("/login?google=failed", status_code=303)
    redirect_uri = GOOGLE_REDIRECT_URI or (PUBLIC_BASE_URL + "/auth/google/callback" if PUBLIC_BASE_URL else str(request.url_for("google_callback")))
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            token_response = await client.post("https://oauth2.googleapis.com/token", data={"code": code, "client_id": GOOGLE_CLIENT_ID, "client_secret": GOOGLE_CLIENT_SECRET, "redirect_uri": redirect_uri, "grant_type": "authorization_code"})
            token_response.raise_for_status()
            access_token = token_response.json().get("access_token")
            profile_response = await client.get("https://openidconnect.googleapis.com/v1/userinfo", headers={"Authorization": f"Bearer {access_token}"})
            profile_response.raise_for_status()
            profile = profile_response.json()
        email = (profile.get("email") or "").strip().lower()
        name = (profile.get("name") or email.split("@")[0]).strip()[:100]
        if not email or profile.get("email_verified") is not True:
            return RedirectResponse("/login?google=unverified", status_code=303)
        ensure_user_index()
        user = users.find_one({"email": email})
        if not user:
            result = users.insert_one({"name": name, "email": email, "google_sub": profile.get("sub"), "auth_provider": "google"})
            user = users.find_one({"_id": result.inserted_id})
        else:
            users.update_one({"_id": user["_id"]}, {"$set": {"google_sub": profile.get("sub"), "auth_provider": "google"}})
        request.session.clear()
        request.session["user_id"] = str(user["_id"])
        return RedirectResponse("/dashboard", status_code=303)
    except Exception:
        logging.exception("Google OAuth callback failed")
        return RedirectResponse("/login?google=failed", status_code=303)
