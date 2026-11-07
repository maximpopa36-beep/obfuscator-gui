from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from proteus.core.config import Config, ValidationConfig
from proteus.core.errors import (
    ConfigError,
    MappingError,
    UnsupportedLanguageError,
    UnsupportedPassError,
)
from proteus.core.mapping import NameMapping, mapping_entries
from proteus.core.pipeline import ObfuscationPipeline
from proteus.core.registry import default_registry

APP = '''"""pipeline app"""
__all__ = ["main"]

def helper(value):
    return value + "!"

def main():
    print(helper("hello"))

if __name__ == "__main__":
    main()
'''


class RegistryTests(unittest.TestCase):
    def test_lists_supported_and_unsupported_plugins(self) -> None:
        registry = default_registry()
        descriptions = {item.language: item for item in registry.describe()}
        self.assertTrue(descriptions["python"].supported)
        self.assertFalse(descriptions["java"].supported)
        self.assertIn("not supported", descriptions["java"].reason or "")

    def test_unknown_and_unsupported_languages(self) -> None:
        registry = default_registry()
        with self.assertRaises(UnsupportedLanguageError):
            registry.create("java")
        with self.assertRaises(UnsupportedLanguageError):
            registry.create("cobol")


class MappingTests(unittest.TestCase):
    def test_round_trip_and_collision_detection(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "mapping.json"
            mapping = NameMapping("seed")
            generated = mapping.mangle(
                language="python", namespace="mod", original="value", kind="local"
            )
            self.assertTrue(generated.startswith("_0x"))
            mapping.save(path)

            loaded = NameMapping.load(path)
            self.assertEqual(loaded.seed, "seed")
            again = loaded.mangle(
                language="python", namespace="mod", original="value", kind="local"
            )
            self.assertEqual(generated, again)

            with self.assertRaises(MappingError):
                loaded.mangle(
                    language="python",
                    namespace="mod",
                    original="value",
                    kind="local",
                    reserved={generated},
                )

    def test_mapping_entries_are_flattened_for_display(self) -> None:
        mapping = NameMapping("seed")
        generated = mapping.mangle(
            language="python", namespace="mod", original="value", kind="local"
        )
        entries = mapping_entries(mapping.as_dict())
        self.assertEqual(entries, [("python", "mod", "local", "value", generated)])

        with self.assertRaises(MappingError):
            mapping_entries({"version": 1, "seed": "seed"})


class ConfigTests(unittest.TestCase):
    def test_loads_relative_paths_and_plugin_options(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "src").mkdir()
            (root / "configs").mkdir()
            config_path = root / "configs" / "proteus.toml"
            config_path.write_text(
                """
[project]
input = "../src"
output = "../dist"
language = "python"
passes = ["rename", "strings"]
seed = "config-seed"
mapping = "../map.json"

[project.validation]
compile = false

[python.rename]
module_symbols = true
""",
                encoding="utf-8",
            )
            config = Config.load(config_path)
            self.assertEqual(config.input, (root / "src").resolve())
            self.assertEqual(config.output, (root / "dist").resolve())
            self.assertEqual(config.mapping, (root / "map.json").resolve())
            self.assertEqual(config.passes, ("rename", "strings"))
            self.assertFalse(config.validation.compile)
            self.assertEqual(config.plugin_options["rename"]["module_symbols"], True)

    def test_accepts_utf8_bom_from_windows_editors(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "src").mkdir()
            config_path = root / "proteus.toml"
            body = (
                '[project]\ninput = "src"\noutput = "dist"\n'
                'language = "python"\nseed = "bom-seed"\n'
            )
            config_path.write_bytes(b"\xef\xbb\xbf" + body.encode("utf-8"))
            config = Config.load(config_path)
            self.assertEqual(config.input, (root / "src").resolve())
            self.assertEqual(config.seed, "bom-seed")


class PipelineTests(unittest.TestCase):
    def _config(self, root: Path, **overrides) -> Config:
        source = root / "src"
        source.mkdir(exist_ok=True)
        (source / "app.py").write_text(APP, encoding="utf-8")
        values = dict(
            input=source,
            output=root / "dist",
            language="python",
            passes=("rename", "opaque", "strings"),
            seed="pipeline-seed",
            mapping=root / "mapping.json",
            plugin_options={"rename": {"module_symbols": True}, "opaque": {"probability": 1.0}},
            validation=ValidationConfig(compile=True),
        )
        values.update(overrides)
        return Config(**values)

    def test_end_to_end_and_reproducible_with_mapping(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = self._config(root)
            result = ObfuscationPipeline(config).run()
            output = root / "dist" / "app.py"
            self.assertTrue(output.exists())
            self.assertTrue((root / "mapping.json").exists())
            self.assertEqual(result.seed, "pipeline-seed")

            first = output.read_text(encoding="utf-8")
            completed = subprocess.run(
                [sys.executable, str(output)],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertEqual(completed.stdout, "hello!\n")

            ObfuscationPipeline(config).run()
            second = output.read_text(encoding="utf-8")
            self.assertEqual(first, second)
            mapping = json.loads((root / "mapping.json").read_text(encoding="utf-8"))
            self.assertEqual(mapping["seed"], "pipeline-seed")
            self.assertTrue(mapping["names"])

    def test_dry_run_writes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = self._config(root, dry_run=True)
            result = ObfuscationPipeline(config).run()
            self.assertTrue(result.dry_run)
            self.assertFalse((root / "dist").exists())
            self.assertFalse((root / "mapping.json").exists())

    def test_collect_previews_returns_generated_text(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = self._config(root, dry_run=True, collect_previews=True)
            result = ObfuscationPipeline(config).run()
            self.assertEqual(len(result.files), 1)
            preview = result.files[0].preview
            self.assertIsNotNone(preview)
            assert preview is not None
            self.assertIn("def main", preview)
            self.assertNotEqual(preview, APP)

    def test_seed_mismatch_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ObfuscationPipeline(self._config(root)).run()
            conflicting = self._config(root, seed="another-seed")
            with self.assertRaises(ConfigError):
                ObfuscationPipeline(conflicting).run()

    def test_unsupported_pass_is_rejected_before_writing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = self._config(root, passes=("rename", "not-a-pass"))
            with self.assertRaises(UnsupportedPassError):
                ObfuscationPipeline(config).run()
            self.assertFalse((root / "dist").exists())

    def test_input_must_not_equal_output(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "src"
            source.mkdir()
            config = Config(
                input=source,
                output=source,
                language="python",
                passes=("rename",),
                validation=ValidationConfig(compile=True),
            )
            with self.assertRaises(ConfigError):
                ObfuscationPipeline(config).run()


if __name__ == "__main__":
    unittest.main()
