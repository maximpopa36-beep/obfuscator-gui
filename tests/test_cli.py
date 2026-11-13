from __future__ import annotations

import io
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from proteus.cli import build_parser, main
from proteus.i18n import set_language


class CliTests(unittest.TestCase):
    def tearDown(self) -> None:
        set_language("en")

    def test_mode_flag_is_parsed(self) -> None:
        args = build_parser().parse_args(
            ["obfuscate", "-c", "proteus.toml", "--mode", "aggressive"]
        )
        self.assertEqual(args.mode, "aggressive")

    def test_unknown_mode_is_rejected_by_argparse(self) -> None:
        with self.assertRaises(SystemExit):
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                build_parser().parse_args(
                    ["obfuscate", "-c", "proteus.toml", "--mode", "turbo"]
                )

    def test_modes_command_lists_every_preset(self) -> None:
        output, code = self._run(["modes"])
        self.assertEqual(code, 0)
        for name in ("safe", "balanced", "aggressive", "maximum"):
            self.assertIn(name, output)

    def test_language_flag_before_subcommand_localizes_output(self) -> None:
        output, code = self._run(["--lang", "ru", "modes"])
        self.assertEqual(code, 0)
        self.assertIn("Библиотечный (безопасный)", output)
        self.assertIn("проходы:", output)
        self.assertIn("риск:", output)

    def test_language_flag_after_subcommand_is_accepted(self) -> None:
        output, code = self._run(["modes", "--lang", "ru"])
        self.assertEqual(code, 0)
        self.assertIn("Сбалансированный", output)

    def test_environment_variable_localizes_output(self) -> None:
        with mock.patch.dict(os.environ, {"PROTEUS_LANG": "ru"}):
            output, code = self._run(["modes"])
        self.assertEqual(code, 0)
        self.assertIn("Максимальный (закрытый мир)", output)

    def test_russian_help_is_translated(self) -> None:
        with self.assertRaises(SystemExit) as captured:
            with redirect_stdout(io.StringIO()) as buffer:
                main(["--lang", "ru", "--help"])
        self.assertEqual(captured.exception.code, 0)
        output = buffer.getvalue()
        self.assertIn("использование:", output)
        self.assertIn("язык интерфейса", output)
        self.assertIn("позиционные аргументы:", output)

    def test_doctor_reports_environment_and_plugins(self) -> None:
        output, code = self._run(["doctor"])
        self.assertEqual(code, 0)
        self.assertIn("Proteus environment", output)
        self.assertIn("Python:", output)
        self.assertIn("Language plugins", output)

    def test_argparse_errors_are_translated(self) -> None:
        buffer = io.StringIO()
        with self.assertRaises(SystemExit) as captured:
            with redirect_stderr(buffer):
                main(["--lang", "ru", "obfuscate"])
        self.assertEqual(captured.exception.code, 2)
        error = buffer.getvalue()
        self.assertIn("обязательные аргументы не указаны", error)
        self.assertIn("ошибка:", error)

    def _run(self, argv: list[str]) -> tuple[str, int]:
        buffer = io.StringIO()
        with mock.patch("proteus.cli.logging.basicConfig"):
            with redirect_stdout(buffer):
                code = main(argv)
        return buffer.getvalue(), code


if __name__ == "__main__":
    unittest.main()
