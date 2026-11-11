from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from proteus.core.config import Config, ValidationConfig
from proteus.core.pipeline import ObfuscationPipeline
from proteus.plugins.java.classfile import ClassFile

SOURCE = """\
public class Main {
    private static int secretCounter = 40;
    private final String label;
    private int calls;

    private Main(String label) {
        this.label = label;
    }

    private int compute(int delta) {
        calls += 1;
        return secretCounter + delta;
    }

    private static String describe(String name) {
        return "Hello, " + name;
    }

    public static void main(String[] args) {
        Main app = new Main("x");
        System.out.println(app.compute(2));
        System.out.println(describe("Proteus"));
        Runnable task = () -> System.out.println(app.compute(1));
        task.run();
        System.out.println(new Nested().call());
        Object[] values = new Nested[1];
        values[0] = new Nested();
        System.out.println(((Nested[]) values).length);
        System.out.println(app.calls);
    }

    static class Nested {
        private String inner() {
            return describe("nested");
        }

        String call() {
            return inner();
        }
    }
}
"""


def _find_java_tool(name: str) -> Path | None:
    executable = f"{name}.exe" if os.name == "nt" else name
    # Prefer a full JDK (including ~/.jdks) over a bare Java 8 runtime on PATH.
    roots = [
        Path(os.environ.get("JAVA_HOME", "")) if os.environ.get("JAVA_HOME") else None,
        Path.home() / ".jdks",
        Path("C:/Program Files/Java"),
        Path("C:/Program Files/Eclipse Adoptium"),
    ]
    for root in roots:
        if root is None or not root.exists():
            continue
        for candidate in sorted(root.rglob(executable)):
            return candidate
    found = shutil.which(executable)
    return Path(found) if found else None


JAVA = _find_java_tool("java")
JAVAC = _find_java_tool("javac")
AVAILABLE = JAVA is not None and JAVAC is not None


@unittest.skipUnless(AVAILABLE, "a JDK with javac/java is required")
class JavaPluginTests(unittest.TestCase):
    def _compile(self, root: Path) -> Path:
        source = root / "Main.java"
        source.write_text(SOURCE, encoding="utf-8")
        classes = root / "classes"
        classes.mkdir()
        completed = subprocess.run(
            [
                str(JAVAC),
                "-encoding",
                "UTF-8",
                "-g",
                "-d",
                str(classes),
                str(source),
            ],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return classes

    def _run(self, classpath: Path) -> str:
        completed = subprocess.run(
            [str(JAVA), "-cp", str(classpath), "Main"],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return completed.stdout

    def _config(self, root: Path, source: Path, **overrides) -> Config:
        values = dict(
            input=source,
            output=root / "dist",
            language="java",
            passes=("rename",),
            seed="java-seed",
            mapping=root / "mapping.json",
            validation=ValidationConfig(compile=True),
        )
        values.update(overrides)
        return Config(**values)

    def test_round_trip_preserves_class_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            classes = self._compile(root)
            original = (classes / "Main.class").read_bytes()
            self.assertEqual(ClassFile.parse(original).to_bytes(), original)

    def test_renames_private_members_and_preserves_behaviour(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            classes = self._compile(root)
            expected = self._run(classes)

            result = ObfuscationPipeline(self._config(root, classes)).run()
            self.assertEqual(result.errors, ())
            output_dir = root / "dist"
            self.assertEqual(self._run(output_dir), expected)

            renamed = (output_dir / "Main.class").read_bytes()
            parsed = ClassFile.parse(renamed)
            names = {
                parsed.utf8(member.name_index)
                for member in (*parsed.fields, *parsed.methods)
            }
            self.assertNotIn("secretCounter", names)
            self.assertNotIn("compute", names)
            self.assertNotIn("describe", names)
            self.assertIn("main", names)
            self.assertTrue(any(name.startswith("_0x") for name in names))
            self.assertIn(b"Hello, ", renamed)
            mapping = (root / "mapping.json").read_text(encoding="utf-8")
            self.assertIn("java", mapping)
            self.assertIn("secretCounter", mapping)

    def test_renames_a_fat_jar(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            classes = self._compile(root)
            expected = self._run(classes)
            jar = root / "app.jar"
            jar_tool = _find_java_tool("jar")
            self.assertIsNotNone(jar_tool, "the JDK jar tool is required")
            completed = subprocess.run(
                [str(jar_tool), "cf", str(jar), "-C", str(classes), "."],
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)

            result = ObfuscationPipeline(self._config(root, jar)).run()
            self.assertEqual(result.errors, ())
            output_jar = root / "dist" / "app.jar"
            self.assertTrue(output_jar.exists())
            completed = subprocess.run(
                [str(JAVA), "-cp", str(output_jar), "Main"],
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertEqual(completed.stdout, expected)
            entries = __import__(
                "proteus.plugins.java.classfile", fromlist=["read_jar"]
            ).read_jar(output_jar.read_bytes())
            names = {
                entry.class_file.utf8(member.name_index)
                for entry in entries
                if entry.class_file is not None
                for member in (*entry.class_file.fields, *entry.class_file.methods)
            }
            self.assertNotIn("secretCounter", names)

    def test_renames_package_private_classes_and_updates_output_paths(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            classes = self._compile(root)
            expected = self._run(classes)
            config = self._config(
                root,
                classes,
                plugin_options={
                    "rename": {
                        "members": "private",
                        "locals": True,
                        "classes": "package",
                        "preserve": ["main"],
                    }
                },
            )
            result = ObfuscationPipeline(config).run()
            self.assertEqual(result.errors, ())
            output_dir = root / "dist"
            names = {path.name for path in output_dir.glob("*.class")}
            self.assertIn("Main.class", names)
            self.assertNotIn("Main$Nested.class", names)
            self.assertEqual(self._run(output_dir), expected)

            renamed_nested = next(
                path for path in output_dir.glob("*.class") if path.name != "Main.class"
            )
            parsed = ClassFile.parse(renamed_nested.read_bytes())
            self.assertFalse(parsed.name.startswith("Main$"))
            self.assertIn("class", (root / "mapping.json").read_text(encoding="utf-8"))

    def test_serializable_classes_are_left_alone(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "Data.java"
            source.write_text(
                "import java.io.Serializable;\n"
                "public class Data implements Serializable {\n"
                "  private int secret = 7;\n"
                "  private int read() { return secret; }\n"
                "  public int value() { return read(); }\n"
                "  public static void main(String[] args) {\n"
                "    System.out.println(new Data().value());\n"
                "  }\n"
                "}\n",
                encoding="utf-8",
            )
            classes = root / "classes"
            classes.mkdir()
            completed = subprocess.run(
                [str(JAVAC), "-g", "-d", str(classes), str(source)],
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            result = ObfuscationPipeline(self._config(root, classes)).run()
            self.assertEqual(result.errors, ())
            output = (root / "dist" / "Data.class").read_bytes()
            self.assertIn(b"secret", output)
            completed = subprocess.run(
                [str(JAVA), "-cp", str(root / "dist"), "Data"],
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertEqual(completed.stdout.strip(), "7")


if __name__ == "__main__":
    unittest.main()
