"""Zero-dependency End-to-End Authenticated Encryption (Encrypt-then-MAC) for P2P packets.

The cloud signaling/relay server only ever sees {v, nonce, ciphertext, mac} and never
possesses the shared circle passphrase or plaintext.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import struct
from typing import Any


def _derive_keys(passphrase: str) -> tuple[bytes, bytes]:
    master = hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"), b"agentlink-p2p-e2ee-v1", 50_000, dklen=64)
    return master[:32], master[32:]


def _keystream(enc_key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        block = hashlib.sha256(enc_key + nonce + struct.pack("!Q", counter)).digest()
        out.extend(block)
        counter += 1
    return bytes(out[:length])


def encrypt_envelope(passphrase: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Encrypt a JSON payload into an authenticated E2EE envelope."""
    enc_key, mac_key = _derive_keys(passphrase)
    nonce = os.urandom(16)
    plaintext = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    stream = _keystream(enc_key, nonce, len(plaintext))
    ciphertext = bytes(a ^ b for a, b in zip(plaintext, stream))
    mac = hmac.new(mac_key, b"v1" + nonce + ciphertext, hashlib.sha256).digest()
    return {
        "v": 1,
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "ciphertext": base64.b64encode(ciphertext).decode("ascii"),
        "mac": base64.b64encode(mac).decode("ascii"),
    }


def decrypt_envelope(passphrase: str, envelope: dict[str, Any]) -> dict[str, Any]:
    """Verify MAC and decrypt an E2EE envelope. Raises ValueError on tampering or wrong key."""
    if int(envelope.get("v", 0)) != 1:
        raise ValueError("Unsupported E2EE envelope version")
    enc_key, mac_key = _derive_keys(passphrase)
    nonce = base64.b64decode(envelope["nonce"])
    ciphertext = base64.b64decode(envelope["ciphertext"])
    given_mac = base64.b64decode(envelope["mac"])
    expected_mac = hmac.new(mac_key, b"v1" + nonce + ciphertext, hashlib.sha256).digest()
    if not hmac.compare_digest(given_mac, expected_mac):
        raise ValueError("E2EE 校验失败（密文被篡改或双方加密口令不一致）")
    stream = _keystream(enc_key, nonce, len(ciphertext))
    plaintext = bytes(a ^ b for a, b in zip(ciphertext, stream))
    return json.loads(plaintext.decode("utf-8"))
