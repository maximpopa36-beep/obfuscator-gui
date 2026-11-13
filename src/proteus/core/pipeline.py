"""The parse -> transform -> emit pipeline."""

from __future__ import annotations

import fnmatch
import logging
import os
import subprocess
import tempfile
from pathlib import Path, PurePosixPath
from typing import Iterable

from ..i18n import tr
from ..plugins.base import Obfuscator
from .config import Config
from .context import TransformContext
from .errors import (
    ConfigError,
    ParseError,
    ProteusError,
    TransformError,
    UnsupportedPassError,
    ValidationError,
)
from .mapping import NameMapping
from .registry import PluginRegistry, default_registry
from .rng import SeedMaterial, new_master_seed
from .types import EmittedUnit, FileResult, PipelineResult, SourceUnit


class ObfuscationPipeline:
    def __init__(
        self,
        config: Config,
        registry: PluginRegistry | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self.config = config
        self.registry = registry or default_registry()
        self.logger = logger or logging.getLogger("proteus")

    def run(self) -> PipelineResult:
        cfg = self.config
        if cfg.input.resolve() == cfg.output.resolve():
            raise ConfigError(
                "project.input and project.output must differ; use a separate "
                "output directory so an interrupted build cannot destroy sources"
            )
        plugin = self.registry.create(cfg.language, cfg.plugin_options)
        missing = [name for name in cfg.passes if name not in plugin.capabilities]
        if missing:
            raise UnsupportedPassError(
                f"plugin {cfg.language!r} does not implement pass(es): "
                + ", ".join(missing)
            )

        seed, mapping = self._load_seed_and_mapping()
        sources = tuple(self._discover(plugin))
        self._check_overwrite(sources)
        self.logger.info(
            tr("language=%s files=%d seed=%s passes=%s"),
            cfg.language,
            len(sources),
            seed.master,
            ",".join(cfg.passes),
        )

        results: list[FileResult] = []
        errors: list[tuple[str, str]] = []
        try:
            plugin.prepare(sources, self._make_context("__package__", seed, mapping))
            for unit in sources:
                try:
                    result = self._process(plugin, unit, seed, mapping)
                    results.append(result)
                    if result.output is not None:
                        self.logger.info(tr("wrote %s"), result.output)
                    else:
                        self.logger.info(
                            tr("validated %s (dry run)"), unit.relative_path
                        )
                except ProteusError as exc:
                    message = f"{unit.relative_path}: {exc}"
                    if cfg.fail_fast:
                        raise
                    self.logger.error(message)
                    errors.append((unit.relative_path, str(exc)))

            if not cfg.dry_run:
                runtime_files = self._finalize_runtime(plugin, seed, mapping)
                for relative, text in runtime_files.items():
                    target = self._safe_output_path(relative)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    self._atomic_write(target, text.encode("utf-8"))
                    self.logger.info(tr("wrote runtime file %s"), target)

            self._save_mapping(mapping)
            if not cfg.dry_run and cfg.validation.command and not errors:
                self._run_validation_command()
        except Exception:
            # The mapping is valuable even for a failed build: it prevents a
            # retry from assigning different names to already emitted files.
            self._save_mapping(mapping)
            raise
        finally:
            try:
                plugin.close()
            except Exception:  # pragma: no cover - defensive cleanup
                self.logger.warning(tr("plugin cleanup failed"), exc_info=True)

        return PipelineResult(
            files=tuple(results),
            seed=seed.master,
            mapping_path=cfg.mapping,
            dry_run=cfg.dry_run,
            errors=tuple(errors),
        )

    # ------------------------------------------------------------------ setup

    def _load_seed_and_mapping(self) -> tuple[SeedMaterial, NameMapping]:
        cfg = self.config
        loaded: NameMapping | None = None
        if cfg.mapping and cfg.mapping.exists():
            loaded = NameMapping.load(cfg.mapping)
            if cfg.seed and cfg.seed != loaded.seed:
                raise ConfigError(
                    "project.seed differs from the seed stored in the mapping "
                    f"file ({cfg.mapping}). Delete the mapping to re-key the build."
                )
        master = loaded.seed if loaded else (cfg.seed or new_master_seed())
        mapping = loaded or NameMapping(master)
        return SeedMaterial(master), mapping

    def _discover(self, plugin: Obfuscator) -> Iterable[SourceUnit]:
        cfg = self.config
        extensions = tuple(ext.lower() for ext in plugin.extensions)
        output_resolved = cfg.output.resolve()

        def excluded(relative: str) -> bool:
            posix = PurePosixPath(relative)
            return any(
                fnmatch.fnmatch(relative, pattern)
                or posix.match(pattern)
                for pattern in cfg.excludes
            )

        if cfg.input.is_file():
            if cfg.input.suffix.lower() not in extensions:
                raise ConfigError(
                    f"{cfg.input} does not match plugin extensions {extensions}"
                )
            if excluded(cfg.input.name):
                return
            yield SourceUnit(
                path=cfg.input,
                relative_path=cfg.input.name,
                raw=cfg.input.read_bytes(),
            )
            return

        for path in sorted(cfg.input.rglob("*")):
            if not path.is_file() or path.suffix.lower() not in extensions:
                continue
            try:
                path.resolve().relative_to(output_resolved)
            except ValueError:
                pass
            else:
                # Never re-obfuscate the previous output when it sits inside
                # the input tree.
                continue
            relative = path.relative_to(cfg.input).as_posix()
            if excluded(relative):
                continue
            yield SourceUnit(path=path, relative_path=relative, raw=path.read_bytes())

    def _check_overwrite(self, sources: tuple[SourceUnit, ...]) -> None:
        cfg = self.config
        if cfg.dry_run or cfg.overwrite:
            return
        for unit in sources:
            target = self._target_for(unit)
            if target.exists():
                raise ConfigError(
                    f"output already exists: {target}; set project.overwrite=true "
                    "or use --overwrite"
                )

    # --------------------------------------------------------------- per file

    def _process(
        self,
        plugin: Obfuscator,
        unit: SourceUnit,
        seed: SeedMaterial,
        mapping: NameMapping,
    ) -> FileResult:
        cfg = self.config
        ctx = self._make_context(unit.relative_path, seed, mapping)

        try:
            tree = plugin.parse(unit, ctx)
        except ProteusError:
            raise
        except Exception as exc:
            raise ParseError(f"parse failed: {type(exc).__name__}: {exc}") from exc

        try:
            tree = plugin.transform(tree, unit, ctx)
        except ProteusError:
            raise
        except Exception as exc:
            raise TransformError(
                f"transform failed: {type(exc).__name__}: {exc}"
            ) from exc

        try:
            emitted = plugin.emit(tree, unit, ctx)
        except ProteusError:
            raise
        except Exception as exc:
            raise TransformError(f"emit failed: {type(exc).__name__}: {exc}") from exc

        if isinstance(emitted, str):
            emitted = EmittedUnit(emitted)
        if not isinstance(emitted, EmittedUnit):
            raise TransformError("plugin.emit() must return EmittedUnit")

        payload = (
            emitted.data
            if emitted.data is not None
            else emitted.text.encode(emitted.encoding)
        )
        preview_text = (
            emitted.preview if emitted.preview is not None else emitted.text
        )

        if cfg.validation.compile:
            try:
                plugin.validate(emitted, unit, ctx)
            except ProteusError:
                raise
            except Exception as exc:
                raise ValidationError(
                    f"validation failed: {type(exc).__name__}: {exc}"
                ) from exc

        target = None
        if not cfg.dry_run:
            if emitted.relative_path:
                target = self._safe_output_path(emitted.relative_path)
            else:
                target = self._target_for(unit)
            target.parent.mkdir(parents=True, exist_ok=True)
            self._atomic_write(target, payload)

        return FileResult(
            source=unit.path,
            output=target,
            output_bytes=len(payload),
            passes=cfg.passes,
            metadata={"warnings": ctx.warnings},
            preview=preview_text if cfg.collect_previews else None,
        )

    def _make_context(
        self, relative_path: str, seed: SeedMaterial, mapping: NameMapping
    ) -> TransformContext:
        cfg = self.config
        return TransformContext(
            config=cfg,
            seed=seed,
            mapping=mapping,
            language=cfg.language,
            options=dict(cfg.plugin_options),
            relative_path=relative_path,
            logger=self.logger,
            _file_rng=seed.rng(f"file:{relative_path}:view"),
        )

    # ------------------------------------------------------------------ output

    def _target_for(self, unit: SourceUnit) -> Path:
        cfg = self.config
        if cfg.input.is_file():
            if cfg.output.exists() and cfg.output.is_dir():
                return cfg.output / unit.name
            if cfg.output.suffix.lower() == cfg.input.suffix.lower():
                return cfg.output
            return cfg.output / unit.name
        return cfg.output / PurePosixPath(unit.relative_path)

    def _safe_output_path(self, relative: str) -> Path:
        pure = PurePosixPath(relative)
        if pure.is_absolute() or ".." in pure.parts:
            raise TransformError(f"unsafe generated output path: {relative!r}")
        return self._output_root() / pure

    def _output_root(self) -> Path:
        cfg = self.config
        if cfg.input.is_file():
            if cfg.output.exists() and cfg.output.is_dir():
                return cfg.output
            if cfg.output.suffix.lower() == cfg.input.suffix.lower():
                return cfg.output.parent
        return cfg.output

    def _atomic_write(self, target: Path, data: bytes) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=target.name + ".", suffix=".tmp", dir=str(target.parent)
        )
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
            os.replace(tmp_name, target)
        finally:
            try:
                os.unlink(tmp_name)
            except FileNotFoundError:
                pass

    def _save_mapping(self, mapping: NameMapping) -> None:
        if self.config.dry_run or self.config.mapping is None:
            return
        mapping.save(self.config.mapping)
        self.logger.info(tr("saved mapping to %s"), self.config.mapping)

    def _finalize_runtime(
        self, plugin: Obfuscator, seed: SeedMaterial, mapping: NameMapping
    ) -> dict[str, str]:
        ctx = self._make_context("__runtime__", seed, mapping)
        return dict(plugin.finalize(ctx))

    # -------------------------------------------------------------- validation

    def _run_validation_command(self) -> None:
        command = self.config.validation.command
        assert command is not None
        cwd = self._output_root()
        cwd.mkdir(parents=True, exist_ok=True)
        self.logger.info(tr("running validation command: %s"), command)
        try:
            completed = subprocess.run(
                command,
                shell=True,
                cwd=str(cwd),
                capture_output=True,
                text=True,
                timeout=self.config.validation.timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ValidationError(
                f"validation command timed out after {self.config.validation.timeout}s"
            ) from exc
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or "").strip()
            raise ValidationError(
                f"validation command exited with {completed.returncode}"
                + (f":\n{detail}" if detail else "")
            )
