"""Prepare a picture for a model: check it really is one, shrink it, and drop hidden data such as location."""
from __future__ import annotations

import base64
import binascii
import io
import warnings

from PIL import Image, ImageOps, UnidentifiedImageError

MAX_BYTES, MAX_SIDE, MAX_PIXELS = 12 * 1024 * 1024, 1568, 60_000_000


def prepare(data_url: str) -> str:
    head, _, body = data_url.partition(",")
    if not head.startswith("data:image/") or not head.endswith(";base64"):
        raise ValueError("attach a picture")
    try:
        raw = base64.b64decode(body, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("that picture did not arrive in one piece") from exc
    if len(raw) > MAX_BYTES:
        raise ValueError("that picture is too large")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            img = Image.open(io.BytesIO(raw), formats=("JPEG", "PNG", "WEBP"))
            if img.width * img.height > MAX_PIXELS:
                raise ValueError("that picture is too large")
            img = ImageOps.exif_transpose(img).convert("RGB")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ValueError("I can only read JPEG, PNG and WebP pictures") from exc
    img.thumbnail((MAX_SIDE, MAX_SIDE))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=85)
    return "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode()
