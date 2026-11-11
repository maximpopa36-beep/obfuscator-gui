"""CrackMe: recover the password accepted by this program.

The password is never stored in plain text.  A PBKDF2-HMAC-SHA256 digest is
compared against the user's input, so the usual way to solve this is to study
the obfuscated code, dump or patch the check, or run a dictionary attack.

Hint: the password is a common English word from password wordlists,
capitalized, followed by 2026 and an exclamation mark.
Length: 13 characters.  Build a custom rule for hashcat mode 10900 (or a
small Python loop) once you have extracted the salt and digest.

Success prints a flag that proves the password was accepted.
"""

from __future__ import annotations

import hashlib
import hmac
import sys

# Salt and verifier for the password.  Both are deliberately non-secret: the
# challenge is to find the *input* that produces the expected digest.
SALT = bytes.fromhex("3c9b5ed14a7f2068b3d8c1e59f4a72d0")
ITERATIONS = 120000
EXPECTED = "f8464124366d5a5d9b00ca367be7fbdc1f50eb29d9ef534c9a12b1850e370ba4"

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


def wait_for_exit() -> None:
    """Keep the console window open when the script is launched directly."""
    try:
        input("Press Enter to exit...")
    except (EOFError, KeyboardInterrupt):
        pass


if __name__ == "__main__":
    exit_code = main()
    # Double-clicking a .py file opens a console that closes as soon as the
    # script ends.  Wait for Enter only in an interactive console; piped input
    # (tests, CI, `echo ... | python`) must not block.
    if getattr(sys.stdin, "isatty", lambda: False)():
        wait_for_exit()
    sys.exit(exit_code)
