"""Deterministic seed derivation.

A single master seed is never used directly.  Every file, pass, and generated
name gets an independent label, and a SHA-256 HMAC derives a child stream.  As
a result the output does not depend on filesystem iteration order, and adding
a file does not silently change the obfuscation of every other file.
"""

from __future__ import annotations

import hashlib
import hmac
import random
import secrets
from dataclasses import dataclass


def new_master_seed() -> str:
    """Return a fresh 256-bit seed suitable for persisting in a mapping file."""

    return secrets.token_hex(32)


@dataclass(frozen=True, slots=True)
class SeedMaterial:
    master: str

    def digest(self, label: str) -> bytes:
        return hmac.new(
            self.master.encode("utf-8"),
            label.encode("utf-8"),
            hashlib.sha256,
        ).digest()

    def hex(self, label: str, length: int = 16) -> str:
        if length <= 0 or length > 64:
            raise ValueError("length must be between 1 and 64")
        return self.digest(label).hex()[:length]

    def rng(self, label: str) -> random.Random:
        return random.Random(int.from_bytes(self.digest(label), "big"))
