"""CrackMe: recover the password accepted by this program.

The password is never stored in plain text.  A PBKDF2-HMAC-SHA256 digest is
compared against the user's input, so the usual way to solve this is to study
the obfuscated code, dump or patch the check, or run a dictionary attack.

Success prints a flag that proves the password was accepted.
"""

from __future__ import annotations

import hashlib
import hmac
import sys

# Salt and verifier for the password.  Both are deliberately non-secret: the
# challenge is to find the *input* that produces the expected digest.
SALT = bytes.fromhex("9f2c7a41d3b58e60aa14c9f27b3d8051")
ITERATIONS = 120000
EXPECTED = "75385ea9a774cb8cd483e0fda422fa523178a4b1d0fef2de077446862d4495ed"

BANNER = "=== Proteus CrackMe (Python) ==="
PROMPT = "Enter the password: "
SUCCESS = "Access granted. The password is correct!"
FLAG = "PROTEUS{pbkdf2_is_not_an_obfuscator}"
FAILURE = "Access denied. Wrong password."


def derive(candidate: str) -> str:
    """Derive the verifier for a candidate password."""
    raw = hashlib.pbkdf2_hmac(
        "sha256",
        candidate.encode("utf-8"),
        SALT,
        ITERATIONS,
        dklen=32,
    )
    return raw.hex()


def verify(candidate: str) -> bool:
    """Constant-time comparison against the stored verifier."""
    return hmac.compare_digest(derive(candidate), EXPECTED)


def main() -> int:
    print(BANNER)
    try:
        candidate = input(PROMPT)
    except (EOFError, KeyboardInterrupt):
        print("\nCancelled.")
        return 2

    if verify(candidate.strip()):
        print(SUCCESS)
        print("Flag:", FLAG)
        return 0

    print(FAILURE)
    return 1


if __name__ == "__main__":
    sys.exit(main())
