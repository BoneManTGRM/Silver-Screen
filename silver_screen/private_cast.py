"""Authenticate the studio's encrypted character pack outside the web root."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

FILES = ("toprock.png", "footwork.png", "freeze.png", "callout.png", "avatar.png", "break.wav")
PACK = Path(__file__).with_name("character_data")
VARIABLE = "SILVER_SCREEN_CHARACTER_KEY"


def open_pack(directory: Path, key: bytes) -> TemporaryDirectory:
    """Use fixed names, a fresh owner-only directory and authenticated filenames."""
    if len(key) != 32:
        raise ValueError("The character pack requires a 256-bit key.")
    cipher = AESGCM(key)
    # On Railway the process can use private RAM-backed storage.
    ram = Path("/dev/shm")
    target = TemporaryDirectory(prefix="cast-", dir=ram if os.access(ram, os.W_OK) else None)
    try:
        for filename in FILES:
            encrypted = (directory / (filename + ".enc")).read_bytes()
            aad = ("silver-screen/character/v1/" + filename).encode()
            data = cipher.decrypt(encrypted[:12], encrypted[12:], aad)
            dest = Path(target.name, filename)
            fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as output:
                output.write(data)
    except BaseException:
        target.cleanup()
        raise
    return target


def unlock():
    """Run once in the password-protected web process, never during image builds."""
    secret = os.environ.pop(VARIABLE, None)
    if not secret:
        return None
    try:
        return open_pack(PACK, bytes.fromhex(secret))
    except Exception:
        raise RuntimeError("Could not authenticate the private character pack.") from None
