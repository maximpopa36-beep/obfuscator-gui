"""JVM bytecode plugin placeholder.

A production implementation should consume ``.class`` files after compilation
(ASM or a JVM agent), not Java source.  Identifier renaming therefore belongs
to a bytecode/classfile pass, with a separate source-level mapping if stack
traces must remain readable.
"""

from __future__ import annotations

from ..base import UnsupportedPlugin


class JavaObfuscator(UnsupportedPlugin):
    language = "java"
    extensions = (".class", ".jar")
    capabilities = frozenset({"rename", "strings", "opaque", "flatten"})
    display_name = "Java bytecode (ASM backend, not installed)"
    reason = (
        "the ASM/JVM backend is not bundled; compile sources first and install "
        "the optional proteus-java backend"
    )
