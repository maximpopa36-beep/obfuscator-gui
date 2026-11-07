"""Language plugins live in subpackages.

The core imports them lazily through :mod:`proteus.core.registry` so that an
optional backend (Babel, a JVM toolchain, ...) is only required when its
language is actually used.
"""

from __future__ import annotations

__all__ = ["Obfuscator", "UnsupportedPlugin"]

from .base import Obfuscator, UnsupportedPlugin
