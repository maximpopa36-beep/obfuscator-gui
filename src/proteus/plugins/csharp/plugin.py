"""C# / .NET plugin placeholder.

Prefer a Roslyn (Microsoft.CodeAnalysis) or Mono.Cecil backend.  Source-level
rewriting with regexes is not acceptable for production: preprocessor
directives, partial classes, and expression trees make it unsound.
"""

from __future__ import annotations

from ..base import UnsupportedPlugin


class CSharpObfuscator(UnsupportedPlugin):
    language = "csharp"
    extensions = (".cs",)
    capabilities = frozenset({"rename", "strings", "opaque", "flatten"})
    display_name = "C# (Roslyn backend, not installed)"
    reason = (
        "the Roslyn/.NET backend is not bundled; install the optional "
        "proteus-csharp backend"
    )
