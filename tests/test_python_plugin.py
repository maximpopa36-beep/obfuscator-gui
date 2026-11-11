from __future__ import annotations

import unittest

from helpers import obfuscate, run_python


class PythonRenameTests(unittest.TestCase):
    def test_renames_locals_closures_and_module_symbols(self) -> None:
        source = '''"""doc"""
__all__ = ["main"]

class Greeter:
    def greet(self, name):
        prefix = "hi "
        return prefix + name

def add(a, b):
    total = a + b
    return total

def outer(x):
    y = x
    def inner(z):
        nonlocal y
        y += z
        return y
    return inner(2)

def main():
    print(add(2, 3))
    print(outer(10))
    print(Greeter().greet("bob"))

if __name__ == "__main__":
    main()
'''
        output, _ = obfuscate(
            source,
            passes=("rename",),
            options={"rename": {"module_symbols": True}},
        )
        self.assertNotIn("def add", output)
        self.assertNotIn("class Greeter", output)
        self.assertIn("def main", output)
        self.assertIn("nonlocal", output)
        self.assertEqual(run_python(source), run_python(output))

    def test_comprehension_first_iterable_uses_enclosing_binding(self) -> None:
        source = '''def identity(x):
    values = [x for x in x]
    return values

def main():
    print(identity([1, 2, 3]))
'''
        output, _ = obfuscate(
            source,
            passes=("rename",),
            options={"rename": {"module_symbols": True}},
        )
        self.assertEqual(run_python(source), run_python(output))

    def test_dynamic_name_access_disables_renaming(self) -> None:
        source = '''SECRET = "value"

def helper():
    return globals()["SECRET"]

def main():
    print(helper())
'''
        output, _ = obfuscate(
            source,
            passes=("rename",),
            options={"rename": {"module_symbols": True}},
        )
        self.assertIn("def helper", output)
        self.assertIn("SECRET", output)
        self.assertEqual(run_python(source), run_python(output))

    def test_imported_names_are_preserved(self) -> None:
        source = '''import math
from math import sqrt

def main():
    print(math.floor(2.9))
    print(sqrt(9))
'''
        output, _ = obfuscate(
            source,
            passes=("rename",),
            options={"rename": {"module_symbols": True}},
        )
        self.assertIn("import math", output)
        self.assertIn("from math import sqrt", output)
        self.assertEqual(run_python(source), run_python(output))

    def test_pep695_type_parameters_are_not_confused_with_module_names(self) -> None:
        import ast
        import sys

        if sys.version_info < (3, 12):
            self.skipTest("PEP 695 requires Python 3.12+")
        source = '''class T:
    pass

def identity[T](value: T) -> T:
    return value

def main():
    print(identity(5))
'''
        output, _ = obfuscate(
            source,
            passes=("rename",),
            options={"rename": {"module_symbols": True}},
        )
        functions = [
            node
            for node in ast.walk(ast.parse(output))
            if isinstance(node, ast.FunctionDef) and node.type_params
        ]
        self.assertEqual(len(functions), 1)
        self.assertEqual(functions[0].type_params[0].name, "T")
        self.assertEqual(functions[0].args.args[0].annotation.id, "T")
        self.assertEqual(functions[0].returns.id, "T")
        self.assertEqual(run_python(source), run_python(output))

    def test_global_declaration_and_module_variable_are_updated(self) -> None:
        source = '''COUNTER = 0

def bump():
    global COUNTER
    COUNTER += 1

def main():
    bump()
    bump()
    print(COUNTER)
'''
        output, _ = obfuscate(
            source,
            passes=("rename",),
            options={
                "rename": {"module_symbols": True, "module_variables": True}
            },
        )
        self.assertNotIn("COUNTER", output)
        self.assertEqual(run_python(source), run_python(output))


class PythonStringTests(unittest.TestCase):
    def test_encrypts_payload_but_not_protocol_strings(self) -> None:
        source = '''"""module doc"""
__all__ = ["main"]

class Slot:
    __slots__ = ("value",)

    def __init__(self):
        self.value = "secret-value"

def classify(value):
    match value:
        case "yes":
            return "matched"
        case _:
            return "other"

def main():
    print(Slot().value)
    print(classify("yes"))
    print("top-secret")

if __name__ == "__main__":
    main()
'''
        output, _ = obfuscate(source, passes=("strings",))
        self.assertNotIn("secret-value", output)
        self.assertNotIn("top-secret", output)
        self.assertNotIn("matched", output)
        self.assertIn("module doc", output)
        self.assertIn("__slots__ = ('value',)", output)
        self.assertEqual(run_python(source), run_python(output))

    def test_round_trip_unicode(self) -> None:
        source = '''def main():
    print("Привет, мир")
'''
        output, _ = obfuscate(source, passes=("strings",))
        self.assertNotIn("Привет", output)
        self.assertEqual(run_python(source), run_python(output))

    def test_round_trip_lone_surrogate(self) -> None:
        source = '''def main():
    value = "\\ud800"
    print(len(value), ord(value))
'''
        output, _ = obfuscate(source, passes=("strings",))
        self.assertEqual(run_python(source), run_python(output))

    def test_both_codecs_round_trip(self) -> None:
        source = '''def main():
    for value in ("ascii", "Привет", "a" * 100):
        print(value)
'''
        for codec in ("hmac", "xor"):
            with self.subTest(codec=codec):
                output, _ = obfuscate(
                    source,
                    passes=("strings",),
                    options={"strings": {"codec": codec}},
                )
                self.assertEqual(run_python(source), run_python(output))

    def test_unknown_codec_is_rejected(self) -> None:
        from proteus.core.errors import ConfigError

        with self.assertRaises(ConfigError):
            obfuscate(
                "print('x')\n",
                passes=("strings",),
                options={"strings": {"codec": "rot13"}},
            )

    def test_chunking_and_variants_round_trip(self) -> None:
        source = '''def main():
    for value in ("abcdefghijklmnopqrstuvwxyz", "Привет, мир", "x"):
        print(value)
'''
        for codec in ("hmac", "xor"):
            for chunk_size in (0, 1, 4, 32):
                for variants in (1, 3, 8):
                    with self.subTest(
                        codec=codec, chunk_size=chunk_size, variants=variants
                    ):
                        output, _ = obfuscate(
                            source,
                            passes=("strings",),
                            options={
                                "strings": {
                                    "codec": codec,
                                    "chunk_size": chunk_size,
                                    "decoder_variants": variants,
                                }
                            },
                        )
                        self.assertEqual(run_python(source), run_python(output))
                        self.assertNotIn("abcdefghijklmnopqrstuvwxyz", output)

    def test_multiple_decoders_are_emitted(self) -> None:
        import ast

        source = 'def main():\n    print("secret-value")\n'
        output, _ = obfuscate(
            source,
            passes=("strings",),
            options={"strings": {"decoder_variants": 4}},
        )
        functions = [
            node.name
            for node in ast.parse(output).body
            if isinstance(node, ast.FunctionDef)
        ]
        self.assertEqual(len([name for name in functions if name != "main"]), 4)
        self.assertEqual(run_python(source), run_python(output))

    def test_invalid_string_options_are_rejected(self) -> None:
        from proteus.core.errors import ConfigError

        for options in (
            {"chunk_size": -1},
            {"decoder_variants": 0},
            {"decoder_variants": 9},
            {"unknown": 1},
        ):
            with self.subTest(options=options):
                with self.assertRaises(ConfigError):
                    obfuscate(
                        "print('x')\n",
                        passes=("strings",),
                        options={"strings": options},
                    )


class PythonOpaqueTests(unittest.TestCase):
    def test_opaque_predicate_is_always_true_and_runs_once(self) -> None:
        source = '''def combine(a, b):
    total = a + b
    return total

def main():
    print(combine(2, 3))
'''
        output, _ = obfuscate(
            source,
            passes=("opaque",),
            options={"opaque": {"probability": 1.0}},
        )
        self.assertIn("else:", output)
        self.assertEqual(run_python(source), run_python(output))


class PythonFlattenTests(unittest.TestCase):
    def test_flattens_straight_line_function(self) -> None:
        source = '''def calc(a, b, c):
    first = a + b
    second = b * c
    combined = first - second
    return combined

def main():
    print(calc(5, 2, 3))
'''
        output, _ = obfuscate(
            source,
            passes=("flatten",),
            options={"flatten": {"min_statements": 3}},
        )
        self.assertIn("while True", output)
        self.assertEqual(run_python(source), run_python(output))

    def test_does_not_flatten_compound_control_flow(self) -> None:
        source = '''def guarded():
    try:
        return 1
    except Exception:
        return 0

def main():
    print(guarded())
'''
        output, _ = obfuscate(
            source,
            passes=("flatten",),
            options={"flatten": {"min_statements": 2}},
        )
        self.assertNotIn("while True", output)
        self.assertEqual(run_python(source), run_python(output))

    def test_last_statement_executes_exactly_once(self) -> None:
        source = '''def main():
    a = 1
    b = 2
    c = 3
    print(a + b + c)

if __name__ == "__main__":
    main()
'''
        output, _ = obfuscate(
            source,
            passes=("flatten",),
            options={"flatten": {"min_statements": 3}},
        )
        self.assertEqual(run_python(output), "6\n")


class AllPassesTests(unittest.TestCase):
    def test_full_pipeline_preserves_behaviour_and_is_reproducible(self) -> None:
        source = '''"""demo"""
__all__ = ["main"]

class Greeter:
    def greet(self, name):
        return "hello, " + name

def stats(a, b, c):
    first = a + b
    second = b * c
    combined = first - second
    return combined

def main():
    print(Greeter().greet("world"))
    print(stats(5, 2, 3))
    print("secret")

if __name__ == "__main__":
    main()
'''
        options = {
            "rename": {"module_symbols": True},
            "opaque": {"probability": 1.0},
            "flatten": {"min_statements": 3},
        }
        first, mapping_a = obfuscate(
            source,
            passes=("flatten", "rename", "opaque", "strings"),
            options=options,
        )
        second, mapping_b = obfuscate(
            source,
            passes=("flatten", "rename", "opaque", "strings"),
            options=options,
        )
        self.assertEqual(first, second)
        self.assertEqual(mapping_a.as_dict(), mapping_b.as_dict())
        self.assertIn("while True", first)
        self.assertNotIn("secret", first)
        self.assertEqual(run_python(source), run_python(first))

        third, _ = obfuscate(
            source,
            passes=("flatten", "rename", "opaque", "strings"),
            options=options,
            seed="different-seed",
        )
        self.assertNotEqual(first, third)
        self.assertEqual(run_python(source), run_python(third))


if __name__ == "__main__":
    unittest.main()
