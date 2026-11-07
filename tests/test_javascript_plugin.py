from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from proteus.core.config import Config, ValidationConfig
from proteus.core.pipeline import ObfuscationPipeline
from proteus.plugins.javascript.plugin import (
    JavaScriptObfuscator,
    _bridge_dir,
    _node_executable,
)

AVAILABLE = _node_executable() is not None and _bridge_dir() is not None


@unittest.skipUnless(AVAILABLE, "Node.js and the Babel bridge are required")
class JavaScriptPluginTests(unittest.TestCase):
    def _build(
        self,
        source: str,
        *,
        filename: str = "app.js",
        passes: tuple[str, ...] = ("flatten", "rename", "opaque", "strings"),
        options: dict | None = None,
    ) -> tuple[str, Path]:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        input_file = root / filename
        input_file.write_text(source, encoding="utf-8")
        output = root / "dist"
        config = Config(
            input=input_file,
            output=output,
            language="javascript",
            passes=passes,
            seed="javascript-seed",
            mapping=root / "mapping.json",
            plugin_options=options
            or {
                "rename": {
                    "locals": True,
                    "module_symbols": True,
                    "module_variables": True,
                },
                "strings": {"min_length": 1},
                "opaque": {"probability": 1.0},
                "flatten": {"min_statements": 3},
            },
            validation=ValidationConfig(compile=True),
        )
        result = ObfuscationPipeline(config).run()
        self.assertEqual(result.errors, ())
        target = output / filename
        self.assertTrue(target.exists())
        completed = subprocess.run(
            ["node", str(target)],
            cwd=output,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return completed.stdout, target

    def test_renames_strings_and_opaque_predicates(self) -> None:
        source = """function add(a, b) {
  const total = a + b;
  return total;
}

function main() {
  console.log(add(2, 3));
  console.log("secret-payload");
}

main();
"""
        stdout, target = self._build(source)
        output = target.read_text(encoding="utf-8")
        self.assertEqual(stdout, "5\nsecret-payload\n")
        self.assertNotIn("function add", output)
        self.assertNotIn("secret-payload", output)
        self.assertIn("else", output)

    def test_flattens_straight_line_expression_bodies(self) -> None:
        source = """function calc(a, b, c) {
  a = a + b;
  b = b * c;
  console.log(a - b);
}

calc(5, 2, 3);
"""
        stdout, target = self._build(source)
        output = target.read_text(encoding="utf-8")
        self.assertEqual(stdout, "1\n")
        self.assertIn("while (true)", output)

    def test_exports_keep_their_public_names(self) -> None:
        source = """export function add(a, b) {
  return a + b;
}

console.log(add(2, 3));
"""
        stdout, target = self._build(source, filename="app.mjs")
        output = target.read_text(encoding="utf-8")
        self.assertEqual(stdout, "5\n")
        self.assertIn("export function add", output)

    def test_mapping_is_recorded_and_reused(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        source = root / "app.js"
        source.write_text("function add(a, b) {\n  return a + b;\n}\n", encoding="utf-8")
        output = root / "dist"
        config = Config(
            input=source,
            output=output,
            language="javascript",
            passes=("rename",),
            seed="javascript-seed",
            mapping=root / "mapping.json",
            plugin_options={"rename": {"module_symbols": True}},
            validation=ValidationConfig(compile=True),
        )
        ObfuscationPipeline(config).run()
        first = (output / "app.js").read_text(encoding="utf-8")
        mapping = (root / "mapping.json").read_text(encoding="utf-8")
        self.assertIn("javascript", mapping)
        ObfuscationPipeline(config).run()
        second = (output / "app.js").read_text(encoding="utf-8")
        self.assertEqual(first, second)


class JavaScriptSupportTests(unittest.TestCase):
    def test_plugin_exposes_all_capabilities(self) -> None:
        self.assertEqual(
            JavaScriptObfuscator.capabilities,
            frozenset({"rename", "strings", "opaque", "flatten"}),
        )

    def test_unknown_option_table_is_rejected(self) -> None:
        from proteus.core.errors import ConfigError

        with self.assertRaises(ConfigError):
            JavaScriptObfuscator({"unknown": {}})


if __name__ == "__main__":
    unittest.main()
