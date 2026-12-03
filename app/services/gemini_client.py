"""Central Gemini client setup with timeouts and bounded transient retries."""
from __future__ import annotations
import logging
import time
from app.config import GEMINI_API_KEY, GEMINI_TIMEOUT_SECONDS, GEMINI_MAX_RETRIES

log = logging.getLogger(__name__)


def create_gemini_client():
    if not GEMINI_API_KEY:
        return None
    from google import genai
    from google.genai import types
    return genai.Client(
        api_key=GEMINI_API_KEY,
        http_options=types.HttpOptions(timeout=GEMINI_TIMEOUT_SECONDS * 1000),
    )


def _is_transient(error: Exception) -> bool:
    message = str(error).lower()
    name = type(error).__name__.lower()
    return any(token in message or token in name for token in (
        "429", "500", "502", "503", "504", "rate limit", "resource exhausted",
        "temporarily unavailable", "service unavailable", "deadline", "timeout",
        "connection reset", "connection aborted", "server error",
    ))


def generate_content_with_retry(client, *, model: str, contents, config=None):
    """Call the current google-genai SDK and retry only transient failures."""
    if client is None:
        raise RuntimeError("GEMINI_API_KEY is not configured.")
    attempts = GEMINI_MAX_RETRIES + 1
    for attempt in range(attempts):
        try:
            kwargs = {"model": model, "contents": contents}
            if config is not None:
                kwargs["config"] = config
            return client.models.generate_content(**kwargs)
        except Exception as exc:
            if attempt + 1 >= attempts or not _is_transient(exc):
                raise
            delay = min(2 ** attempt, 4)
            log.warning("Gemini transient error (%s); retry %s/%s in %ss", type(exc).__name__, attempt + 1, GEMINI_MAX_RETRIES, delay)
            time.sleep(delay)
