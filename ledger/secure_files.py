"""Authenticated, streaming encryption for private SQL backups."""

import base64
import os
import secrets
from pathlib import Path
from tempfile import NamedTemporaryFile

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

HEADER = b"ManageBills backup v1\n"


def convert(source, target, key, *, decrypt=False):
    """Publish only a complete authenticated result. Never replace a previous snapshot."""
    key_bytes = base64.urlsafe_b64decode(key)
    if len(key_bytes) != 32:
        raise ValueError("Set an independent 32-byte base64 BACKUP_KEY.")
    source, target = Path(source), Path(target)
    with source.open("rb") as src, NamedTemporaryFile(dir=target.parent) as temp:
        if decrypt:
            if src.read(len(HEADER)) != HEADER:
                raise ValueError("Invalid backup format.")
            nonce = src.read(12)
            end = src.seek(-16, os.SEEK_END)
            tag = src.read(16)
            src.seek(len(HEADER) + 12)
            stream = Cipher(algorithms.AES(key_bytes), modes.GCM(nonce, tag)).decryptor()
        else:
            nonce = secrets.token_bytes(12)
            temp.write(HEADER + nonce)
            end = source.stat().st_size
            stream = Cipher(algorithms.AES(key_bytes), modes.GCM(nonce)).encryptor()
        stream.authenticate_additional_data(HEADER)
        while src.tell() < end:
            chunk = src.read(min(1 << 20, end - src.tell()))
            if not chunk:
                raise ValueError("Incomplete backup.")
            temp.write(stream.update(chunk))
        temp.write(stream.finalize())
        if not decrypt:
            temp.write(stream.tag)
        temp.flush()
        os.fsync(temp.fileno())
        os.link(temp.name, target)
