import os
from pathlib import Path

import pytest
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from silver_screen import private_cast as pack


def test_open_authenticate_cleanup(tmp_path, monkeypatch):
    monkeypatch.setattr(pack, "PACK", tmp_path)
    monkeypatch.delenv(pack.VARIABLE, raising=False)
    assert pack.unlock() is None
    key = os.urandom(32)
    cipher = AESGCM(key)
    for name in pack.FILES:
        nonce = os.urandom(12)
        aad = ("silver-screen/character/v1/" + name).encode()
        (tmp_path / (name + ".enc")).write_bytes(nonce + cipher.encrypt(nonce, name.encode(), aad))
    monkeypatch.setenv(pack.VARIABLE, key.hex())
    with pack.unlock() as folder:
        assert pack.VARIABLE not in os.environ
        for name in pack.FILES:
            path = Path(folder, name)
            assert path.read_text() == name
            if os.name == "posix":
                assert path.stat().st_mode & 0o077 == 0
    assert not Path(folder).exists()
    with pytest.raises(InvalidTag):
        pack.open_pack(tmp_path, os.urandom(32))
    first, second = [tmp_path / (name + ".enc") for name in pack.FILES[:2]]
    first.write_bytes(second.read_bytes())
    with pytest.raises(InvalidTag):
        pack.open_pack(tmp_path, key)
    monkeypatch.setenv(pack.VARIABLE, "private-value")
    with pytest.raises(RuntimeError, match="authenticate") as exc:
        pack.unlock()
    assert "private-value" not in str(exc.value)
