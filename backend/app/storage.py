"""Upload storage: streamed to disk under a random name, hashed, size-limited, type-sniffed."""
from __future__ import annotations

import hashlib
import os
import re
import uuid
from dataclasses import dataclass
from pathlib import Path

from fastapi import UploadFile

from .config import get_settings
from .processing.detect import UnsupportedFileError, sniff

CHUNK = 1024 * 1024


class UploadTooLarge(ValueError):
    pass


@dataclass
class StoredFile:
    filename: str
    path: Path
    size: int
    sha256: str
    file_type: str
    mime: str


def safe_filename(name: str | None) -> str:
    name = os.path.basename((name or "upload").replace("\\", "/"))
    name = re.sub(r"[^A-Za-z0-9._\- ()]", "_", name).strip(" .")
    return (name or "upload")[:200]


async def store_upload(upload: UploadFile) -> StoredFile:
    s = get_settings()
    filename = safe_filename(upload.filename)
    ext = Path(filename).suffix.lower()
    limit = s.max_upload_mb * 1024 * 1024
    head = await upload.read(8192)
    if not head:
        raise UnsupportedFileError("File is empty")
    detected = sniff(head, ext)  # raises UnsupportedFileError
    dest = s.storage_dir / f"{uuid.uuid4().hex}{ext}"
    h = hashlib.sha256()
    size = 0
    try:
        with open(dest, "wb") as out:
            chunk = head
            while chunk:
                size += len(chunk)
                if size > limit:
                    raise UploadTooLarge(f"File exceeds {s.max_upload_mb} MB limit")
                h.update(chunk)
                out.write(chunk)
                chunk = await upload.read(CHUNK)
    except Exception:
        dest.unlink(missing_ok=True)
        raise
    return StoredFile(filename, dest, size, h.hexdigest(), detected.file_type, detected.mime)
