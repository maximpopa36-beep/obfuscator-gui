from __future__ import annotations

import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from proteus.cli import build_parser, main


class CliTests(unittest.TestCase):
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
        buffer = io.StringIO()
        with mock.patch("proteus.cli.logging.basicConfig"):
            with redirect_stdout(buffer):
                code = main(["modes"])
        output = buffer.getvalue()
        self.assertEqual(code, 0)
        for name in ("safe", "balanced", "aggressive", "maximum"):
            self.assertIn(name, output)


if __name__ == "__main__":
    unittest.main()
