from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from proteus.core.config import Config, ValidationConfig
from proteus.core.errors import ConfigError
from proteus.core.modes import (
    MODES,
    apply_mode,
    deep_merge,
    get_mode,
    mode_names,
)


class ModePresetTests(unittest.TestCase):
    def test_expected_modes_are_registered(self) -> None:
        self.assertEqual(mode_names(), ("safe", "balanced", "aggressive", "maximum"))
        for name in mode_names():
            preset = MODES[name]
            self.assertEqual(preset.name, name)
            self.assertTrue(preset.passes)
            self.assertIn("rename", preset.passes)

    def test_unknown_mode_is_rejected(self) -> None:
        with self.assertRaises(ConfigError):
            get_mode("does-not-exist")

    def test_deep_merge_is_recursive_and_does_not_mutate_inputs(self) -> None:
        base = {"a": {"x": 1, "y": 2}, "b": 1}
        override = {"a": {"y": 3}, "c": 4}
        merged = deep_merge(base, override)
        self.assertEqual(merged, {"a": {"x": 1, "y": 3}, "b": 1, "c": 4})
        self.assertEqual(base, {"a": {"x": 1, "y": 2}, "b": 1})
        self.assertEqual(override, {"a": {"y": 3}, "c": 4})

    def test_apply_mode_merges_or_forces_options(self) -> None:
        config = Config(
            input=Path("src"),
            output=Path("dist"),
            language="python",
            passes=("rename",),
            plugin_options={"rename": {"module_symbols": False}},
        )

        merged = apply_mode(config, "aggressive", merge_config=True)
        self.assertEqual(merged.mode, "aggressive")
        self.assertEqual(merged.passes, ("flatten", "rename", "opaque", "strings"))
        self.assertFalse(merged.plugin_options["rename"]["module_symbols"])
        self.assertEqual(merged.plugin_options["opaque"]["probability"], 0.75)

        forced = apply_mode(config, "maximum", merge_config=False)
        self.assertTrue(forced.plugin_options["rename"]["module_symbols"])
        self.assertTrue(forced.plugin_options["rename"]["module_variables"])
        self.assertEqual(forced.plugin_options["opaque"]["probability"], 1.0)


class ConfigModeLoadingTests(unittest.TestCase):
    def _project(self, root: Path, body: str, language: str = "python") -> Path:
        (root / "src").mkdir()
        config_path = root / "proteus.toml"
        config_path.write_text(
            "[project]\n"
            'input = "src"\n'
            'output = "dist"\n'
            f'language = "{language}"\n' + body,
            encoding="utf-8",
        )
        return config_path

    def test_default_mode_is_balanced(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = Config.load(self._project(root, ""))
            self.assertEqual(config.mode, "balanced")
            self.assertEqual(config.passes, ("rename", "opaque", "strings"))
            self.assertEqual(config.plugin_options["rename"]["module_symbols"], False)
            self.assertEqual(config.plugin_options["strings"]["min_length"], 1)

    def test_explicit_passes_and_options_override_the_preset(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            body = (
                'mode = "safe"\n'
                'passes = ["rename"]\n'
                "\n[python.strings]\n"
                "min_length = 7\n"
            )
            config = Config.load(self._project(root, body))
            self.assertEqual(config.mode, "safe")
            self.assertEqual(config.passes, ("rename",))
            self.assertEqual(config.plugin_options["strings"]["min_length"], 7)
            self.assertEqual(config.plugin_options["rename"]["module_symbols"], False)

    def test_non_python_languages_get_their_own_mode_options(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = Config.load(self._project(root, "", language="java"))
            self.assertEqual(config.mode, "balanced")
            self.assertNotIn("module_symbols", config.plugin_options["rename"])
            self.assertEqual(config.plugin_options["rename"]["members"], "private")
            self.assertNotIn("strings", config.plugin_options)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = Config.load(self._project(root, "", language="csharp"))
            self.assertNotIn("strings", config.plugin_options)
            self.assertFalse(config.plugin_options["rename"]["members"])

    def test_unknown_mode_is_rejected_while_loading(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaises(ConfigError):
                Config.load(self._project(root, 'mode = "turbo"\n'))


class ConfigPersistenceTests(unittest.TestCase):
    def test_toml_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "src"
            source.mkdir()
            target = root / "configs" / "proteus.toml"
            original = Config(
                input=source,
                output=root / "dist",
                language="python",
                mode="aggressive",
                passes=("flatten", "rename", "opaque", "strings"),
                seed="round-trip-seed",
                mapping=root / "mapping.json",
                dry_run=True,
                overwrite=False,
                fail_fast=False,
                excludes=("vendor/*", "generated/**"),
                plugin_options={
                    "rename": {
                        "locals": True,
                        "module_symbols": True,
                        "module_variables": False,
                        "preserve": ["main", "self"],
                        "preserve_patterns": ["__*__", "_internal*"],
                        "skip_dynamic_modules": True,
                    },
                    "strings": {"min_length": 3, "codec": "hmac"},
                    "opaque": {"probability": 0.5},
                    "flatten": {"min_statements": 2},
                },
                validation=ValidationConfig(
                    compile=False,
                    command='python -c "print(1)"',
                    timeout=5.0,
                ),
                config_path=target,
            )

            written = original.save()
            self.assertEqual(written, target.resolve())
            self.assertTrue(written.exists())

            loaded = Config.load(written)
            self.assertEqual(loaded.input, original.input)
            self.assertEqual(loaded.output, original.output)
            self.assertEqual(loaded.language, original.language)
            self.assertEqual(loaded.mode, original.mode)
            self.assertEqual(loaded.passes, original.passes)
            self.assertEqual(loaded.seed, original.seed)
            self.assertEqual(loaded.mapping, original.mapping)
            self.assertTrue(loaded.dry_run)
            self.assertFalse(loaded.overwrite)
            self.assertFalse(loaded.fail_fast)
            self.assertEqual(loaded.excludes, original.excludes)
            self.assertEqual(loaded.plugin_options["rename"], original.plugin_options["rename"])
            # Loading applies the aggressive preset, which fills in the
            # string-hardening defaults missing from the file.
            self.assertEqual(
                loaded.plugin_options["strings"],
                {
                    "min_length": 3,
                    "codec": "hmac",
                    "chunk_size": 8,
                    "decoder_variants": 4,
                },
            )
            self.assertEqual(loaded.plugin_options["opaque"], original.plugin_options["opaque"])
            self.assertEqual(loaded.plugin_options["flatten"], original.plugin_options["flatten"])
            self.assertEqual(loaded.validation, original.validation)
            self.assertEqual(loaded.config_path, written)

    def test_save_requires_a_path(self) -> None:
        config = Config(input=Path("src"), output=Path("dist"), language="python")
        with self.assertRaises(ConfigError):
            config.save()


if __name__ == "__main__":
    unittest.main()
