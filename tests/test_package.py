from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from proteus.core.config import Config, ValidationConfig
from proteus.core.pipeline import ObfuscationPipeline


class PackageRewriteTests(unittest.TestCase):
    def _run_package(
        self, files: dict[str, str], *, module_variables: bool = False
    ) -> tuple[Path, str]:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        source = root / "src"
        for relative, text in files.items():
            target = source / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        output = root / "dist"
        config = Config(
            input=source,
            output=output,
            language="python",
            passes=("rename", "strings"),
            seed="package-seed",
            mapping=root / "mapping.json",
            plugin_options={
                "rename": {
                    "module_symbols": True,
                    "module_variables": module_variables,
                }
            },
            validation=ValidationConfig(compile=True),
        )
        result = ObfuscationPipeline(config).run()
        self.assertEqual(result.errors, ())
        completed = subprocess.run(
            [sys.executable, "-m", "pkg.main"],
            cwd=output,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return output, completed.stdout

    def test_from_import_is_rewritten_as_an_alias(self) -> None:
        output, stdout = self._run_package(
            {
                "pkg/__init__.py": "",
                "pkg/math_utils.py": (
                    "def add(a, b):\n"
                    "    return a + b\n"
                ),
                "pkg/main.py": (
                    "from pkg.math_utils import add\n"
                    "print(add(2, 3))\n"
                ),
            }
        )
        self.assertEqual(stdout, "5\n")
        math_source = (output / "pkg" / "math_utils.py").read_text(encoding="utf-8")
        main_source = (output / "pkg" / "main.py").read_text(encoding="utf-8")
        self.assertNotIn("def add", math_source)
        self.assertIn(" as add", main_source)
        self.assertNotIn("import add", main_source)

    def test_module_alias_and_attribute_chain_are_rewritten(self) -> None:
        output, stdout = self._run_package(
            {
                "pkg/__init__.py": "",
                "pkg/math_utils.py": (
                    "def add(a, b):\n"
                    "    return a + b\n"
                ),
                "pkg/main.py": (
                    "import pkg.math_utils as mu\n"
                    "print(mu.add(2, 3))\n"
                    "import pkg.math_utils\n"
                    "print(pkg.math_utils.add(4, 5))\n"
                ),
            }
        )
        self.assertEqual(stdout, "5\n9\n")
        main_source = (output / "pkg" / "main.py").read_text(encoding="utf-8")
        self.assertNotIn(".add(", main_source)

    def test_module_variables_are_rewritten(self) -> None:
        output, stdout = self._run_package(
            {
                "pkg/__init__.py": "",
                "pkg/config.py": 'LIMIT = 7\nNAME = "proteus"\n',
                "pkg/main.py": (
                    "import pkg.config as config\n"
                    "from pkg.config import LIMIT\n"
                    "print(config.LIMIT, LIMIT, config.NAME)\n"
                ),
            },
            module_variables=True,
        )
        self.assertEqual(stdout, "7 7 proteus\n")
        config_source = (output / "pkg" / "config.py").read_text(encoding="utf-8")
        self.assertNotIn("LIMIT =", config_source)

    def test_star_import_disables_target_renaming(self) -> None:
        output, stdout = self._run_package(
            {
                "pkg/__init__.py": "",
                "pkg/math_utils.py": (
                    "def add(a, b):\n"
                    "    return a + b\n"
                ),
                "pkg/main.py": (
                    "from pkg.math_utils import *\n"
                    "print(add(2, 3))\n"
                ),
            }
        )
        self.assertEqual(stdout, "5\n")
        math_source = (output / "pkg" / "math_utils.py").read_text(encoding="utf-8")
        self.assertIn("def add", math_source)

    def test_dynamic_module_is_not_rewritten(self) -> None:
        output, stdout = self._run_package(
            {
                "pkg/__init__.py": "",
                "pkg/registry.py": (
                    "def helper():\n"
                    "    return globals()['helper']\n"
                    "\n"
                    "VALUE = helper\n"
                ),
                "pkg/main.py": (
                    "from pkg.registry import helper\n"
                    "print(helper().__name__)\n"
                ),
            }
        )
        self.assertEqual(stdout, "helper\n")
        registry_source = (output / "pkg" / "registry.py").read_text(encoding="utf-8")
        self.assertIn("def helper", registry_source)


if __name__ == "__main__":
    unittest.main()
