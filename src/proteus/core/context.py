"""Per-file context passed to plugins."""

from __future__ import annotations

import logging
import random
from dataclasses import dataclass, field
from typing import Any, Iterable

from .config import Config
from .mapping import NameMapping
from .rng import SeedMaterial


@dataclass(slots=True)
class TransformContext:
    config: Config
    seed: SeedMaterial
    mapping: NameMapping
    language: str
    options: dict[str, Any]
    relative_path: str
    logger: logging.Logger
    _file_rng: random.Random
    _warnings: list[str] = field(default_factory=list)

    def rng(self, label: str) -> random.Random:
        return self.seed.rng(f"file:{self.relative_path}:{label}")

    def view(self) -> random.Random:
        """Return the per-file stream used for stochastic decisions."""

        return self._file_rng

    def mangle(
        self,
        *,
        namespace: str,
        original: str,
        kind: str,
        reserved: Iterable[str] = (),
    ) -> str:
        return self.mapping.mangle(
            language=self.language,
            namespace=f"{self.relative_path}:{namespace}",
            original=original,
            kind=kind,
            reserved=reserved,
        )

    def unique_name(self, label: str, reserved: Iterable[str] = ()) -> str:
        return self.mangle(
            namespace="runtime",
            original=label,
            kind="runtime",
            reserved=reserved,
        )

    def warn(self, message: str) -> None:
        self._warnings.append(message)
        self.logger.warning("%s: %s", self.relative_path, message)

    @property
    def warnings(self) -> tuple[str, ...]:
        return tuple(self._warnings)
