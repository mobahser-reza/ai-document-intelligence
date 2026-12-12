"""File type detection by magic bytes (never trust the extension alone)."""
from __future__ import annotations

import zipfile
from dataclasses import dataclass
from pathlib import Path

ALLOWED_EXTENSIONS = {
    ".pdf": "pdf",
    ".jpg": "image",
    ".jpeg": "image",
    ".png": "image",
    ".tif": "image",
    ".tiff": "image",
    ".xlsx": "xlsx",
    ".xls": "xls",
    ".csv": "csv",
}

MIME = {
    "pdf": "application/pdf",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "tiff": "image/tiff",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "xls": "application/vnd.ms-excel",
    "csv": "text/csv",
}


class UnsupportedFileError(ValueError):
    pass


@dataclass
class DetectedType:
    file_type: str  # pdf | image | xlsx | xls | csv
    subtype: str  # pdf | jpeg | png | tiff | xlsx | xls | csv
    mime: str


def sniff(head: bytes, extension: str) -> DetectedType:
    """Identify the file from its first bytes; the extension must agree with the content."""
    ext = extension.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise UnsupportedFileError(f"Extension '{ext}' is not supported")
    expected = ALLOWED_EXTENSIONS[ext]

    if head.startswith(b"%PDF-") or (b"%PDF-" in head[:1024] and expected == "pdf"):
        sub = "pdf"
    elif head.startswith(b"\xff\xd8\xff"):
        sub = "jpeg"
    elif head.startswith(b"\x89PNG\r\n\x1a\n"):
        sub = "png"
    elif head[:4] in (b"II*\x00", b"MM\x00*"):
        sub = "tiff"
    elif head.startswith(b"PK\x03\x04"):
        sub = "xlsx"
    elif head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        sub = "xls"
    elif expected == "csv" and _looks_like_text(head):
        sub = "csv"
    else:
        raise UnsupportedFileError("File content does not match any supported format (file may be corrupted)")

    family = {"jpeg": "image", "png": "image", "tiff": "image"}.get(sub, sub)
    if family != expected:
        raise UnsupportedFileError(f"File content ({sub}) does not match its extension ({ext})")
    return DetectedType(file_type=family, subtype=sub, mime=MIME[sub])


def _looks_like_text(head: bytes) -> bool:
    if not head:
        return False
    if b"\x00" in head:
        return False
    for enc in ("utf-8", "utf-8-sig", "cp1252", "latin-1"):
        try:
            head.decode(enc)
            return True
        except UnicodeDecodeError:
            continue
    return False


def check_zip_bomb(path: Path, max_uncompressed_bytes: int) -> None:
    """Reject xlsx archives whose uncompressed size is unreasonable."""
    try:
        with zipfile.ZipFile(path) as zf:
            total = sum(i.file_size for i in zf.infolist())
            if total > max_uncompressed_bytes:
                raise UnsupportedFileError("Spreadsheet archive is too large when decompressed")
            if "[Content_Types].xml" not in zf.namelist():
                raise UnsupportedFileError("Not a valid Office Open XML spreadsheet")
    except zipfile.BadZipFile as exc:
        raise UnsupportedFileError(f"Corrupted xlsx archive: {exc}") from exc
