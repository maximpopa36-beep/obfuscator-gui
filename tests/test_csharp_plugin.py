from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from proteus.core.config import Config, ValidationConfig
from proteus.core.errors import ConfigError
from proteus.core.pipeline import ObfuscationPipeline
from proteus.plugins.csharp.plugin import CSharpObfuscator

DOTNET = shutil.which("dotnet") or shutil.which("dotnet.exe")
AVAILABLE = DOTNET is not None

PROJECT = """\
<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <OutputType>Exe</OutputType>
    <TargetFramework>net8.0</TargetFramework>
    <ImplicitUsings>enable</ImplicitUsings>
    <Nullable>enable</Nullable>
    <AssemblyName>Sample</AssemblyName>
  </PropertyGroup>
</Project>
"""

SOURCE = """\
using System;

namespace SampleApp
{
    internal sealed class Calculator
    {
        private int operations = 0;
        private readonly int offset;

        public Calculator(int offset)
        {
            this.offset = offset;
        }

        private int Accumulate(int left, int right)
        {
            operations += 1;
            return left + right + offset;
        }

        public int Run(int seed)
        {
            int total = Accumulate(seed, 3);
            string label = "total";
            Console.WriteLine($"{label}={total} ops={operations}");
            return total;
        }
    }

    internal static class Program
    {
        private static void Main()
        {
            Calculator calculator = new Calculator(4);
            _ = calculator.Run(2);
        }
    }
}
"""


def _build_and_run(project: Path) -> str:
    assert DOTNET is not None
    completed = subprocess.run(
        [DOTNET, "build", str(project), "-c", "Release", "--nologo", "-v", "q"],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
        cwd=project,
    )
    if completed.returncode != 0:
        raise AssertionError(completed.stdout + completed.stderr)
    completed = subprocess.run(
        [DOTNET, "run", "--project", str(project), "-c", "Release", "--no-build"],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
        cwd=project,
    )
    if completed.returncode != 0:
        raise AssertionError(completed.stdout + completed.stderr)
    return completed.stdout


@unittest.skipUnless(AVAILABLE, "the .NET SDK is required")
class CSharpPluginTests(unittest.TestCase):
    def _workspace(self, root: Path, source: str = SOURCE) -> tuple[Path, Path]:
        project = root / "app"
        project.mkdir()
        (project / "Sample.csproj").write_text(PROJECT, encoding="utf-8")
        (project / "Program.cs").write_text(source, encoding="utf-8")
        sources = root / "src"
        sources.mkdir()
        (sources / "Program.cs").write_text(source, encoding="utf-8")
        return project, sources

    def _config(self, root: Path, source: Path, **overrides) -> Config:
        values = dict(
            input=source,
            output=root / "out",
            language="csharp",
            passes=("rename",),
            seed="csharp-seed",
            mapping=root / "mapping.json",
            validation=ValidationConfig(compile=True),
        )
        values.update(overrides)
        return Config(**values)

    def test_renames_locals_and_parameters_and_keeps_behaviour(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project, sources = self._workspace(root)
            expected = _build_and_run(project)

            result = ObfuscationPipeline(self._config(root, sources)).run()
            self.assertEqual(result.errors, ())
            output = root / "out" / "Program.cs"
            generated = output.read_text(encoding="utf-8")
            self.assertIn("_0x", generated)
            self.assertNotIn("int total =", generated)
            self.assertNotIn("{label}", generated)
            # Public API names stay intact so external call sites keep working.
            self.assertIn("Run", generated)
            self.assertIn("Calculator", generated)

            (project / "Program.cs").write_text(generated, encoding="utf-8")
            self.assertEqual(_build_and_run(project), expected)

            mapping = json.loads((root / "mapping.json").read_text(encoding="utf-8"))
            names = mapping["names"]
            self.assertTrue(
                any(
                    key.startswith("csharp\x1fProgram.cs:cs:")
                    and "\x1flocal\x1ftotal" in key
                    for key in names
                ),
                names,
            )
            self.assertTrue(
                any("\x1fparameter\x1fleft" in key for key in names), names
            )

    def test_private_members_are_opt_in(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project, sources = self._workspace(root)
            default = ObfuscationPipeline(self._config(root, sources)).run()
            self.assertEqual(default.errors, ())
            text = (root / "out" / "Program.cs").read_text(encoding="utf-8")
            self.assertIn("Accumulate", text)
            self.assertIn("operations", text)

            enabled = ObfuscationPipeline(
                self._config(
                    root,
                    sources,
                    output=root / "out-members",
                    plugin_options={"rename": {"members": True}},
                )
            ).run()
            self.assertEqual(enabled.errors, ())
            text = (root / "out-members" / "Program.cs").read_text(encoding="utf-8")
            self.assertNotIn("Accumulate", text)
            self.assertNotIn("operations", text)
            (project / "Program.cs").write_text(text, encoding="utf-8")
            self.assertEqual(_build_and_run(project).strip(), "total=9 ops=1")

    def test_rejects_unknown_options(self) -> None:
        with self.assertRaises(ConfigError):
            CSharpObfuscator({"rename": {"protocol": "il"}})
        with self.assertRaises(ConfigError):
            CSharpObfuscator({"strings": {}})
        with self.assertRaises(ConfigError):
            CSharpObfuscator({"rename": {"locals": "sometimes"}})

    def test_renames_a_compiled_assembly_and_keeps_behaviour(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project, sources = self._workspace(root)
            expected = _build_and_run(project).strip()

            build_dir = project / "bin" / "Release" / "net8.0"
            assembly = build_dir / "Sample.dll"
            runtimeconfig = build_dir / "Sample.runtimeconfig.json"
            self.assertTrue(assembly.is_file(), build_dir)
            self.assertTrue(runtimeconfig.is_file(), build_dir)

            shutil.copy2(runtimeconfig, sources / runtimeconfig.name)
            shutil.copy2(assembly, sources / assembly.name)
            original_output = _run_assembly(sources / assembly.name)
            self.assertEqual(original_output.strip(), expected)

            result = ObfuscationPipeline(
                self._config(
                    root,
                    sources,
                    plugin_options={"rename": {"members": True}},
                    validation=ValidationConfig(compile=False),
                )
            ).run()
            self.assertEqual(result.errors, ())

            output_dir = root / "out"
            generated = output_dir / assembly.name
            self.assertTrue(generated.is_file(), output_dir)
            shutil.copy2(runtimeconfig, output_dir / runtimeconfig.name)
            self.assertEqual(_run_assembly(generated).strip(), expected)

            raw = generated.read_bytes()
            self.assertNotIn(b"Accumulate", raw)
            self.assertNotIn(b"operations", raw)

            mapping = json.loads((root / "mapping.json").read_text(encoding="utf-8"))
            names = mapping["names"]
            self.assertTrue(any("\x1fmethod\x1fAccumulate" in key for key in names), names)
            self.assertTrue(any("\x1ffield\x1foperations" in key for key in names), names)


def _run_assembly(dll: Path) -> str:
    assert DOTNET is not None
    completed = subprocess.run(
        [DOTNET, str(dll)],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
        cwd=dll.parent,
    )
    if completed.returncode != 0:
        raise AssertionError(completed.stdout + completed.stderr)
    return completed.stdout


if __name__ == "__main__":
    unittest.main()
