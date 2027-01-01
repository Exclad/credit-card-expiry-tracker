from __future__ import annotations

import hashlib
import os
import re
import uuid
from pathlib import Path

PICTURE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}
MAX_PICTURE_BYTES = 5 * 1024 * 1024


def _suffix(data: bytes) -> str | None:
    """Go by the contents, because a filename or a declared type can say anything."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return None


def picture_label(filename: str) -> str:
    """Name a picture for people, without the fingerprint that save_picture adds."""
    return re.sub(r"-[0-9a-f]{12}$", "", filename.rsplit(".", 1)[0]).replace("_", " ")


def save_picture(folder: Path, data: bytes, label: str) -> str:
    """Store an uploaded picture and return its filename. The sender's own filename is never used."""
    if len(data) > MAX_PICTURE_BYTES:
        raise ValueError("That picture is too large. Choose one under 5 MB")
    suffix = _suffix(data)
    if not suffix:
        raise ValueError("That file isn’t a picture this app can show. Choose a PNG, JPG or WebP")
    fingerprint = hashlib.sha256(data).hexdigest()[:12]
    name = "_".join(re.findall(r"[^\W_]+", label))[:40].rstrip("_") or "Card"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        for known in folder.glob(f"*-{fingerprint}{suffix}"):
            if known.is_file() and known.read_bytes() == data:
                return known.name
        # Write beside the target, then rename, so a half-written picture is never listed.
        partial = folder / f".{uuid.uuid4().hex}.part"
        try:
            partial.write_bytes(data)
            os.replace(partial, folder / f"{name}-{fingerprint}{suffix}")
        finally:
            partial.unlink(missing_ok=True)
    except OSError as exc:
        raise ValueError("The picture couldn’t be saved. Check that the app can write to its card_images folder") from exc
    return f"{name}-{fingerprint}{suffix}"
