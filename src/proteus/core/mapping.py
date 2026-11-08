"""Persistent, collision-checked identifier mapping.

The mapping is intentionally language-neutral: a plugin supplies a namespace
(module + lexical scope), an original identifier, and a kind.  The core owns
allocation so the same input and seed always produce the same output and a
partially finished run can be resumed without reusing a name.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import keyword
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

from .errors import MappingError

_SEP = "\x1f"
_VERSION = 1


def mapping_entries(
    payload: Mapping[str, Any],
) -> list[tuple[str, str, str, str, str]]:
    """Flatten a persisted mapping payload into display/export rows.

    The key format is ``language <SEP> namespace <SEP> kind <SEP> original``.
    Returning a list keeps the GUI and report writers independent of the private
    on-disk key encoding.
    """

    names = payload.get("names")
    if not isinstance(names, Mapping):
        raise MappingError("mapping has no names table")
    entries: list[tuple[str, str, str, str, str]] = []
    for key, generated in names.items():
        if not isinstance(key, str) or not isinstance(generated, str):
            raise MappingError("mapping names table must contain string pairs")
        parts = key.split(_SEP)
        if len(parts) != 4:
            raise MappingError(f"malformed mapping key: {key!r}")
        language, namespace, kind, original = parts
        entries.append((language, namespace, kind, original, generated))
    return sorted(entries, key=lambda item: (item[0], item[1], item[3]))


@dataclass(frozen=True, slots=True)
class MappingChange:
    """One identifier's state when comparing two mapping files.

    ``status`` is ``added`` (only in the newer mapping), ``removed`` (only in
    the older one), ``changed`` (same identifier, different generated name),
    or ``same``.
    """

    status: str
    language: str
    namespace: str
    kind: str
    original: str
    before: str | None
    after: str | None


@dataclass(frozen=True, slots=True)
class MappingComparison:
    before_seed: str
    after_seed: str
    changes: tuple[MappingChange, ...]

    def status(self) -> str:
        return "identical" if not any(
            change.status != "same" for change in self.changes
        ) else "different"

    def counts(self) -> dict[str, int]:
        result = {"added": 0, "removed": 0, "changed": 0, "same": 0}
        for change in self.changes:
            result[change.status] += 1
        return result


def compare_mappings(
    before: Mapping[str, Any], after: Mapping[str, Any]
) -> MappingComparison:
    """Compare two persisted mapping payloads identifier by identifier.

    The comparison intentionally keys on ``(language, namespace, kind,
    original)``.  Two builds with different seeds therefore show every renamed
    identifier as ``changed`` while removed files show as ``removed``.
    """

    before_entries = {
        (language, namespace, kind, original): generated
        for language, namespace, kind, original, generated in mapping_entries(before)
    }
    after_entries = {
        (language, namespace, kind, original): generated
        for language, namespace, kind, original, generated in mapping_entries(after)
    }

    changes: list[MappingChange] = []
    for key in sorted(set(before_entries) | set(after_entries)):
        old = before_entries.get(key)
        new = after_entries.get(key)
        if old is None:
            status = "added"
        elif new is None:
            status = "removed"
        elif old != new:
            status = "changed"
        else:
            status = "same"
        language, namespace, kind, original = key
        changes.append(
            MappingChange(
                status=status,
                language=language,
                namespace=namespace,
                kind=kind,
                original=original,
                before=old,
                after=new,
            )
        )

    return MappingComparison(
        before_seed=_seed_of(before),
        after_seed=_seed_of(after),
        changes=tuple(changes),
    )


def _seed_of(payload: Mapping[str, Any]) -> str:
    seed = payload.get("seed")
    return seed if isinstance(seed, str) else ""


class NameMapping:
    def __init__(
        self,
        seed: str,
        entries: Mapping[str, str] | None = None,
    ) -> None:
        self.seed = seed
        self._entries: dict[str, str] = dict(entries or {})
        # Names generated during this run.  Names loaded from disk are included
        # so a resumed run cannot generate a duplicate.
        self._used: set[str] = set(self._entries.values())
        self._reserved: dict[str, set[str]] = {}

    @classmethod
    def load(cls, path: Path) -> "NameMapping":
        if not path.exists():
            return cls("")
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise MappingError(f"cannot read mapping {path}: {exc}") from exc
        if not isinstance(payload, dict) or payload.get("version") != _VERSION:
            raise MappingError(f"unsupported mapping format in {path}")
        seed = payload.get("seed")
        entries = payload.get("names")
        if not isinstance(seed, str) or not seed:
            raise MappingError(f"mapping {path} has no seed")
        if not isinstance(entries, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in entries.items()
        ):
            raise MappingError(f"mapping {path} has an invalid names table")
        if len(set(entries.values())) != len(entries):
            raise MappingError(f"mapping {path} contains duplicate generated names")
        return cls(seed, entries)

    def _key(self, language: str, namespace: str, original: str, kind: str) -> str:
        return _SEP.join((language, namespace, kind, original))

    def mangle(
        self,
        *,
        language: str,
        namespace: str,
        original: str,
        kind: str,
        reserved: Iterable[str] = (),
    ) -> str:
        """Return a stable, unique replacement for ``original``.

        ``reserved`` is the set of identifiers that already occur in the
        current compilation unit.  It must be supplied on every call so a
        loaded mapping cannot accidentally collide with hand-written code.
        """

        reserved_set = self._reserved.setdefault(namespace, set())
        reserved_set.update(reserved)
        key = self._key(language, namespace, original, kind)
        existing = self._entries.get(key)
        if existing is not None:
            if existing in reserved_set or existing in keyword.kwlist:
                raise MappingError(
                    f"mapped name {existing!r} for {original!r} collides with "
                    f"source identifiers in namespace {namespace!r}"
                )
            return existing

        counter = 0
        while True:
            digest = hmac.new(
                self.seed.encode("utf-8"),
                f"{key}{_SEP}{counter}".encode("utf-8"),
                hashlib.sha256,
            ).hexdigest()
            candidate = f"_0x{digest[:12]}"
            if (
                candidate not in self._used
                and candidate not in reserved_set
                and candidate not in keyword.kwlist
            ):
                break
            counter += 1
            if counter > 100_000:
                raise MappingError("unable to allocate a unique identifier")

        self._entries[key] = candidate
        self._used.add(candidate)
        return candidate

    def as_dict(self) -> dict[str, object]:
        return {
            "version": _VERSION,
            "seed": self.seed,
            "names": dict(sorted(self._entries.items())),
        }

    def record(
        self,
        *,
        language: str,
        namespace: str,
        original: str,
        kind: str,
        generated: str,
    ) -> None:
        """Record a name allocated by an external backend (for example Babel).

        External backends need their own scope-aware allocator.  The core still
        owns persistence and the global uniqueness check, so a resumed build
        cannot reuse a generated name in another file.
        """

        if not generated:
            raise MappingError("generated name must be non-empty")
        key = self._key(language, namespace, original, kind)
        existing = self._entries.get(key)
        if existing is not None:
            if existing != generated:
                raise MappingError(
                    f"external backend proposed {generated!r} for {original!r}, "
                    f"but the mapping already stores {existing!r}"
                )
            return
        if generated in self._used:
            raise MappingError(
                f"external backend reused generated name {generated!r} "
                f"for {original!r} in namespace {namespace!r}"
            )
        self._entries[key] = generated
        self._used.add(generated)

    def save(self, path: Path) -> None:
        """Atomically persist the table.

        The mapping is sensitive: it is the Rosetta Stone for the build.  Keep
        it outside the published artifact and restrict access accordingly.
        """

        path.parent.mkdir(parents=True, exist_ok=True)
        data = json.dumps(self.as_dict(), indent=2, ensure_ascii=False) + "\n"
        fd, tmp_name = tempfile.mkstemp(
            prefix=path.name + ".", suffix=".tmp", dir=str(path.parent)
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(data)
            os.replace(tmp_name, path)
        finally:
            try:
                os.unlink(tmp_name)
            except FileNotFoundError:
                pass

    def __len__(self) -> int:
        return len(self._entries)
