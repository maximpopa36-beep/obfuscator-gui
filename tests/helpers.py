from __future__ import annotations

import io
import logging
from contextlib import redirect_stdout
from pathlib import Path

from proteus.core.config import Config, ValidationConfig
from proteus.core.context import TransformContext
from proteus.core.mapping import NameMapping
from proteus.core.rng import SeedMaterial
from proteus.core.types import SourceUnit
from proteus.plugins.python.plugin import PythonObfuscator

DEFAULT_PASSES = ("rename", "strings", "opaque")


def obfuscate(
    source: str,
    *,
    passes: tuple[str, ...] = DEFAULT_PASSES,
    options: dict | None = None,
    seed: str = "unit-test-seed",
    filename: str = "sample.py",
) -> tuple[str, NameMapping]:
    config = Config(
        input=Path(filename),
        output=Path("unused-output"),
        language="python",
        passes=passes,
        seed=seed,
        validation=ValidationConfig(compile=True),
    )
    material = SeedMaterial(seed)
    mapping = NameMapping(seed)
    ctx = TransformContext(
        config=config,
        seed=material,
        mapping=mapping,
        language="python",
        options=options or {},
        relative_path=filename,
        logger=logging.getLogger("proteus.tests"),
        _file_rng=material.rng(f"file:{filename}:view"),
    )
    plugin = PythonObfuscator(options or {})
    unit = SourceUnit(path=Path(filename), relative_path=filename, raw=source.encode("utf-8"))
    tree = plugin.parse(unit, ctx)
    tree = plugin.transform(tree, unit, ctx)
    emitted = plugin.emit(tree, unit, ctx)
    plugin.validate(emitted, unit, ctx)
    return emitted.text, mapping


def run_python(source: str, name: str = "__main__") -> str:
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        exec(compile(source, "<test>", "exec"), {"__name__": name})
    return buffer.getvalue()
