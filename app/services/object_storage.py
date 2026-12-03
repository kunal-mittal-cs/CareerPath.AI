"""Private object storage with local development and Supabase Storage backends."""
from __future__ import annotations
import mimetypes
import os
import tempfile
from pathlib import Path
from urllib.parse import quote
import httpx
from app.config import FILE_STORAGE_BACKEND, LOCAL_STORAGE_DIR, SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY, SUPABASE_STORAGE_BUCKET


def _key(key: str) -> str:
    clean = str(key or '').replace('\\', '/').lstrip('/')
    if not clean or any(part in {'.', '..'} for part in clean.split('/')):
        raise ValueError('Invalid storage object key.')
    return clean


def put_object(key: str, data: bytes, content_type: str | None = None) -> str:
    key = _key(key)
    mime = content_type or mimetypes.guess_type(key)[0] or 'application/octet-stream'
    if FILE_STORAGE_BACKEND == 'supabase':
        _require_supabase()
        url = f"{SUPABASE_URL}/storage/v1/object/{quote(SUPABASE_STORAGE_BUCKET, safe='')}/{quote(key, safe='/')}"
        response = httpx.post(url, content=data, headers=_headers(mime) | {'x-upsert': 'true'}, timeout=30)
        response.raise_for_status()
    else:
        path = Path(LOCAL_STORAGE_DIR) / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return key


def get_object(key: str) -> bytes:
    key = _key(key)
    if FILE_STORAGE_BACKEND == 'supabase':
        _require_supabase()
        url = f"{SUPABASE_URL}/storage/v1/object/{quote(SUPABASE_STORAGE_BUCKET, safe='')}/{quote(key, safe='/')}"
        response = httpx.get(url, headers=_headers(), timeout=30)
        response.raise_for_status()
        return response.content
    path = Path(LOCAL_STORAGE_DIR) / key
    return path.read_bytes()


def delete_object(key: str) -> None:
    key = _key(key)
    if FILE_STORAGE_BACKEND == 'supabase':
        _require_supabase()
        url = f"{SUPABASE_URL}/storage/v1/object/{quote(SUPABASE_STORAGE_BUCKET, safe='')}/{quote(key, safe='/')}"
        response = httpx.delete(url, headers=_headers(), timeout=30)
        if response.status_code not in (200, 204, 404): response.raise_for_status()
    else:
        (Path(LOCAL_STORAGE_DIR) / key).unlink(missing_ok=True)


def materialize_object(key: str, suffix: str = '') -> Path:
    """Return a temporary local copy for libraries requiring a filesystem path."""
    data = get_object(key)
    fd, name = tempfile.mkstemp(prefix='careerpath-', suffix=suffix or Path(key).suffix)
    os.close(fd)
    path = Path(name)
    path.write_bytes(data)
    return path


def _headers(content_type: str | None = None) -> dict[str, str]:
    headers = {'apikey': SUPABASE_SERVICE_ROLE_KEY, 'Authorization': f'Bearer {SUPABASE_SERVICE_ROLE_KEY}'}
    if content_type: headers['Content-Type'] = content_type
    return headers


def _require_supabase() -> None:
    if not (SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY and SUPABASE_STORAGE_BUCKET):
        raise RuntimeError('Supabase Storage is selected but SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY and SUPABASE_STORAGE_BUCKET are not all configured.')
