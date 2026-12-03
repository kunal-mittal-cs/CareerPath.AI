"""Environment-backed configuration. Optional integrations never block local use."""
from __future__ import annotations

import logging
import os
import secrets
from dotenv import load_dotenv

load_dotenv()

APP_NAME = os.getenv("APP_NAME", "CareerPath.ai").strip() or "CareerPath.ai"
APP_ENV = os.getenv("APP_ENV", "development").strip().lower()
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").strip().upper()
SECRET_KEY = os.getenv("SECRET_KEY", "").strip()
if APP_ENV == "production" and (len(SECRET_KEY) < 32 or SECRET_KEY.startswith("replace-with")):
    raise RuntimeError("Set SECRET_KEY to a unique random value of at least 32 characters in production.")
if not SECRET_KEY:
    SECRET_KEY = secrets.token_urlsafe(48)
    logging.getLogger(__name__).warning("SECRET_KEY is not configured; generated an ephemeral development key. Sessions will not survive a restart.")
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "true" if APP_ENV == "production" else "false").lower() in {"1", "true", "yes", "on"}

# MongoDB remains the persistent application database. The default URI is a
# local MongoDB instance so the public landing page can start without Atlas.
MONGODB_URI = os.getenv("MONGODB_URI", "mongodb://127.0.0.1:27017").strip()
MONGODB_DATABASE = os.getenv("MONGODB_DATABASE", "careerpath").strip() or "careerpath"

AI_PROVIDER = os.getenv("AI_PROVIDER", "gemini").strip().lower()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite"
GEMINI_TIMEOUT_SECONDS = max(5, min(180, int(os.getenv("GEMINI_TIMEOUT_SECONDS", "30"))))
GEMINI_MAX_RETRIES = max(0, min(5, int(os.getenv("GEMINI_MAX_RETRIES", "2"))))
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()
GROQ_TIMEOUT_SECONDS = max(5, min(180, int(os.getenv("GROQ_TIMEOUT_SECONDS", "60"))))
GROQ_MAX_RETRIES = max(0, min(5, int(os.getenv("GROQ_MAX_RETRIES", "2"))))

GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "").strip()
GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
GOOGLE_REDIRECT_URI = os.getenv("GOOGLE_REDIRECT_URI", "").strip()
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")

GROQ_TRANSLATE_TO_ENGLISH = os.getenv("GROQ_TRANSLATE_TO_ENGLISH", "false").lower() in {"1", "true", "yes", "on"}

FILE_STORAGE_BACKEND = os.getenv("FILE_STORAGE_BACKEND", "local").strip().lower()
if FILE_STORAGE_BACKEND not in {"local", "supabase"}:
    raise RuntimeError("FILE_STORAGE_BACKEND must be either 'local' or 'supabase'.")
LOCAL_STORAGE_DIR = os.getenv("LOCAL_STORAGE_DIR", "storage").strip() or "storage"
SUPABASE_URL = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
SUPABASE_SERVICE_ROLE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
SUPABASE_STORAGE_BUCKET = os.getenv("SUPABASE_STORAGE_BUCKET", "careerpath-private").strip()
if FILE_STORAGE_BACKEND == "supabase" and not (SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY):
    raise RuntimeError("Supabase Storage requires SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY.")
MAX_UPLOAD_MB = max(1, min(25, int(os.getenv("MAX_UPLOAD_MB", "5"))))
MAX_AUDIO_MB = max(1, min(50, int(os.getenv("MAX_AUDIO_MB", "15"))))
JOBS_API_TIMEOUT_SECONDS = max(3, min(60, int(os.getenv("JOBS_API_TIMEOUT_SECONDS", "18"))))
