"""Foto's en video's van verificaties: controleren, EXIF (en dus GPS) verwijderen, opslaan en hashen.

De perceptuele hash (dHash) is een vingerafdruk van het héle beeld, inclusief achtergrond.
Twee foto's van verschillende exemplaren van dezelfde kaart lijken op elkaar, maar hebben een
andere achtergrond, hoek en belichting. Bijna identieke hashes betekenen dus vrijwel altijd:
dezelfde foto opnieuw gebruikt (bijv. van een ander account of van internet geplukt).
"""

from __future__ import annotations

import hashlib
import io
import secrets
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

from . import config

MAX_IMAGE_BYTES = 15 * 1024 * 1024
MAX_VIDEO_BYTES = 40 * 1024 * 1024
MAX_SIDE = 2000
NEAR_DUPLICATE = 6      # hammingafstand (van 64 bits) waaronder we 'bijna dezelfde foto' melden
LOOKS_LIKE_SCAN = 10    # afstand tot de officiële scan waaronder het waarschijnlijk geen eigen foto is


class MediaError(ValueError):
    """Melding is veilig om aan de gebruiker te tonen."""


def dhash(img: Image.Image, size: int = 8) -> str:
    gray = img.convert("L").resize((size + 1, size), Image.Resampling.LANCZOS)
    px = list(gray.getdata())
    bits = 0
    for row in range(size):
        for col in range(size):
            left = px[row * (size + 1) + col]
            right = px[row * (size + 1) + col + 1]
            bits = (bits << 1) | (1 if left > right else 0)
    return f"{bits:0{size * size // 4}x}"


def hamming(a: str | None, b: str | None) -> int:
    if not a or not b:
        return 64
    return bin(int(a, 16) ^ int(b, 16)).count("1")


def process_image(data: bytes) -> dict:
    """Valideert een afbeelding en geeft een schone JPEG zonder metadata terug."""
    if not data:
        raise MediaError("Lege foto ontvangen.")
    if len(data) > MAX_IMAGE_BYTES:
        raise MediaError("Foto is te groot (max 15 MB).")
    try:
        with Image.open(io.BytesIO(data)) as probe:
            probe.verify()
        img = Image.open(io.BytesIO(data))
        img = ImageOps.exif_transpose(img)
        img = img.convert("RGB")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as err:
        raise MediaError("Dit bestand is geen geldige foto.") from err
    if min(img.size) < 300:
        raise MediaError("Foto is te klein; de kaart moet goed leesbaar zijn (minimaal 300 pixels).")
    img.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    img.save(out, "JPEG", quality=88, optimize=True)  # zonder exif= -> geen EXIF/GPS in de opslag
    jpeg = out.getvalue()
    return {
        "data": jpeg, "mime": "image/jpeg", "width": img.width, "height": img.height,
        "dhash": dhash(img), "sha256": hashlib.sha256(data).hexdigest(), "size": len(jpeg),
    }


def sniff_video(data: bytes) -> str | None:
    if data[:4] == b"\x1a\x45\xdf\xa3":
        return "video/webm"
    if data[4:8] == b"ftyp":
        return "video/quicktime" if data[8:10] == b"qt" else "video/mp4"
    return None


def process_video(data: bytes) -> dict:
    if not data:
        raise MediaError("Lege video ontvangen.")
    if len(data) > MAX_VIDEO_BYTES:
        raise MediaError("Video is te groot (max 40 MB). Neem maximaal 20 seconden op.")
    mime = sniff_video(data)
    if not mime:
        raise MediaError("Dit bestand is geen geldige video (webm of mp4).")
    return {"data": data, "mime": mime, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data),
            "width": None, "height": None, "dhash": None}


EXT = {"image/jpeg": "jpg", "video/webm": "webm", "video/mp4": "mp4", "video/quicktime": "mov"}


def store(verification_id: int, kind: str, media: dict) -> str:
    rel = Path(f"v{verification_id}") / f"{kind}-{secrets.token_hex(6)}.{EXT[media['mime']]}"
    path = config.UPLOAD_DIR / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(media["data"])
    return str(rel)


def absolute(rel: str) -> Path:
    path = (config.UPLOAD_DIR / rel).resolve()
    if config.UPLOAD_DIR.resolve() not in path.parents:
        raise MediaError("Ongeldig pad.")
    return path


def for_ai(rel: str, max_side: int = 1568) -> bytes:
    """Verkleinde JPEG voor de AI-analyse (Claude werkt het best tot ±1568 pixels)."""
    with Image.open(absolute(rel)) as img:
        img = img.convert("RGB")
        img.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        out = io.BytesIO()
        img.save(out, "JPEG", quality=85)
        return out.getvalue()
