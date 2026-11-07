"""Small demo application used by the Python plugin example.

The build in ``configs/python.toml`` renames the module-level helpers, encrypts
string constants, injects opaque predicates, and flattens ``stats``.
"""

from __future__ import annotations

import math

__all__ = ["main"]

APP_NAME = "Proteus demo"


class Greeter:
    __slots__ = ("greeting",)

    def __init__(self, greeting: str) -> None:
        self.greeting = greeting

    def greet(self, name: str) -> str:
        return self.greeting + ", " + name + "!"


def add(a: int, b: int) -> int:
    total = a + b
    return total


def stats(a: int, b: int, c: int) -> int:
    first = a + b
    second = b * c
    combined = first - second
    return combined


def make_multiplier(factor: int):
    def multiply(value: int) -> int:
        return value * factor

    return multiply


def classify(value: int) -> str:
    match value:
        case 0:
            return "zero"
        case _ if value < 0:
            return "negative"
        case _:
            return "positive"


def main() -> None:
    greeter = Greeter("Hello")
    print(greeter.greet(APP_NAME))
    print(add(2, 3))
    print(stats(5, 2, 3))
    print(make_multiplier(4)(5))
    print(classify(-1))
    print(math.sqrt(81))


if __name__ == "__main__":
    main()
