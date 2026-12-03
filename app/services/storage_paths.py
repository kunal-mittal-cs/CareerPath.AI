"""Path validation helpers for private local file storage."""
from pathlib import Path


def resolve_storage_path(root: Path, stored_path: str) -> Path | None:
    if not stored_path:
        return None
    base = Path(root).resolve()
    candidate = Path(stored_path)
    if not candidate.is_absolute():
        candidate = candidate.resolve()
    else:
        candidate = candidate.resolve()
    try:
        candidate.relative_to(base)
    except ValueError:
        return None
    return candidate if candidate.is_file() else None
