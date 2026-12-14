"""Owner decisions on exact original clips. No media, names or scores in receipts.

Read the existing private archive only on explicit video recovery. Rejection
doesn't erase footage or affect a repaired version with a different digest.
A missing decision never counts as approval. Always screen the picture itself.
"""
from __future__ import annotations

from hashlib import sha256
from io import BytesIO
from threading import Lock

from . import modal_clip_archive as archive

_lock = Lock()
_seen: set[bytes] = set()


def _volume():
    from .modal_renderer import modal_configured
    if not modal_configured():
        return None
    import modal
    return modal.Volume.from_name(archive.CLIPS_VOLUME)


def _path(render_id: str) -> str:
    if not isinstance(render_id, str) or not archive.MODAL_RENDER_ID.fullmatch(render_id):
        raise ValueError("Invalid archive identifier.")
    return render_id + ".rejected"


def _receipt(volume, filename: str, fingerprint: bytes) -> bool:
    # Read one fixed-length record, never arbitrary provider text or paths.
    found = bytearray()
    for piece in volume.read_file(filename):
        if len(found) + len(piece) > 32:
            return False
        found.extend(piece)
    return found == fingerprint


def _remember(fingerprint):
    with _lock:
        _seen.add(fingerprint)


def rejected(data: bytes, *, render_id=None, volume=None) -> bool:
    if not data:
        return False
    fingerprint = sha256(data).digest()
    with _lock:
        if fingerprint in _seen:
            return True
    if not render_id:
        return False
    try:
        filename = _path(render_id)
        if volume is None:
            volume = _volume()
        if volume is None or not _receipt(volume, filename, fingerprint):
            return False
    except Exception:
        # The original is still available to review and remains unscreened.
        return False
    _remember(fingerprint)
    return True


def mark_rejected(render_id: str, data: bytes, *, confirmed: bool, volume=None) -> None:
    """Store a private rejection receipt only for the exact archived original."""
    filename = _path(render_id)
    if confirmed is not True or not data or data[4:8] != b'ftyp':
        raise ValueError("Review and confirm the original clip.")
    if volume is None:
        volume = _volume()
    if volume is None or archive.media_was_deleted(volume, render_id):
        raise ValueError("Original is unavailable.")
    fingerprint = sha256(data).digest()
    if sha256(archive.read_saved_clip(volume, render_id)).digest() != fingerprint:
        raise ValueError("Reopen the current original before deciding.")
    try:
        with volume.batch_upload(force=False) as upload:
            upload.put_file(BytesIO(fingerprint), "/" + filename)
    except Exception:
        # A lost acknowledgement or second tap is safe only for the same file.
        if not _receipt(volume, filename, fingerprint):
            raise
    if not _receipt(volume, filename, fingerprint):
        raise ValueError("The archive could not verify the receipt.")
    _remember(fingerprint)
