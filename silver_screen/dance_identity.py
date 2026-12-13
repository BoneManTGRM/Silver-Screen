"""Session-only pose selection and file checks for authorized adult references.

These checks cannot establish age, identity, ownership or consent.
"""
from __future__ import annotations

from hashlib import sha256
from io import BytesIO

from PIL import Image, ImageOps

from .dance_motion import STANDING

MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_PIXELS = 32_000_000
MAX_EDGE = 2048


def photo_for_take(take: dict, standing: bytes | None, floor: bytes | None) -> bytes:
    """Use the opening move, even in a take containing a level change."""
    moves = take.get("moves")
    if not isinstance(moves, (tuple, list)) or not moves or not isinstance(moves[0], str) or not moves[0].strip():
        raise ValueError("The take requires an opening move.")
    kind, photo = ("standing", standing) if moves[0] in STANDING else ("floor", floor)
    if not isinstance(photo, bytes) or not photo:
        raise ValueError(f"Provide the {kind} reference photo for this take.")
    return photo


def pair_signature(standing: bytes | None, floor: bytes | None) -> str:
    """Bind both slots to the session state, including a missing upload."""
    digest = sha256(b"silver-screen/dance/photo-pair/v1\0")
    for data in (standing, floor):
        if data is None:
            digest.update(b"\x00")
        elif isinstance(data, bytes):
            digest.update(b"\x01")
            digest.update(len(data).to_bytes(8, "big"))
            digest.update(data)
        else:
            raise ValueError("Expected photo bytes.")
    return digest.hexdigest()


def validated_photo(data: bytes) -> bytes:
    """Normalize one still in memory. Preserve orientation and aspect ratio."""
    if not isinstance(data, bytes) or not data or len(data) > MAX_UPLOAD_BYTES:
        raise ValueError("Provide a JPEG or PNG up to 20 MiB.")
    try:
        formats = ("JPEG", "PNG")
        with Image.open(BytesIO(data), formats=formats) as source:
            if source.width * source.height > MAX_PIXELS:
                raise ValueError("Use a reference photo up to 32 megapixels.")
            if getattr(source, "is_animated", False):
                raise ValueError("Use a single still reference photo.")
            source.verify()
        # Reopen after verify() for a full decode, including JPEG scan data.
        with Image.open(BytesIO(data), formats=formats) as source:
            oriented = ImageOps.exif_transpose(source)
            mode = "RGBA" if "A" in oriented.getbands() or "transparency" in oriented.info else "RGB"
            pixels = oriented.convert(mode)
            pixels.thumbnail((MAX_EDGE, MAX_EDGE), Image.Resampling.LANCZOS)
            pixels.info.clear()
            output = BytesIO()
            pixels.save(output, format="PNG")
            return output.getvalue()
    except (OSError, SyntaxError, Image.DecompressionBombError, TypeError, OverflowError) as error:
        raise ValueError("Could not decode a valid JPEG or PNG still.") from error
