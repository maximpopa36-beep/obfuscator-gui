"""JVM class-file reader/writer used by the Java bytecode plugin.

This module deliberately implements only the constant pool, member tables, and
the handful of attributes needed for conservative identifier renaming.  It does
not disassemble bytecode: renaming a field or method changes names and name
references, never instruction offsets or code length.

The implementation follows the JVM specification:

* https://docs.oracle.com/javase/specs/jvms/se17/html/jvms-4.html

Unknown attributes are preserved byte-for-byte.  That is important because a
class file can contain StackMapTable, annotations, debug information, and
vendor-specific attributes that an obfuscator must not silently drop.
"""

from __future__ import annotations

import io
import struct
import zipfile
from dataclasses import dataclass, field
from typing import Iterable, Mapping

from ...core.errors import ParseError, TransformError

MAGIC = 0xCAFEBABE

# Class and member access flags from JVMS 4.6 / 4.5.
ACC_PUBLIC = 0x0001
ACC_PRIVATE = 0x0002
ACC_PROTECTED = 0x0004
ACC_STATIC = 0x0008
ACC_FINAL = 0x0010
ACC_NATIVE = 0x0100
ACC_INTERFACE = 0x0200
ACC_ABSTRACT = 0x0400
ACC_SYNTHETIC = 0x1000
ACC_ANNOTATION = 0x2000
ACC_ENUM = 0x4000

_CP_UTF8 = 1
_CP_INTEGER = 3
_CP_FLOAT = 4
_CP_LONG = 5
_CP_DOUBLE = 6
_CP_CLASS = 7
_CP_STRING = 8
_CP_FIELDREF = 9
_CP_METHODREF = 10
_CP_INTERFACE_METHODREF = 11
_CP_NAME_AND_TYPE = 12
_CP_METHOD_HANDLE = 15
_CP_METHOD_TYPE = 16
_CP_DYNAMIC = 17
_CP_INVOKE_DYNAMIC = 18
_CP_MODULE = 19
_CP_PACKAGE = 20

_MEMBER_ANNOTATION_PREFIXES = (
    "RuntimeVisible",
    "RuntimeInvisible",
    "RuntimeVisibleType",
    "RuntimeInvisibleType",
)


class _Reader:
    __slots__ = ("data", "offset")

    def __init__(self, data: bytes, offset: int = 0) -> None:
        self.data = data
        self.offset = offset

    def u1(self) -> int:
        if self.offset + 1 > len(self.data):
            raise ParseError("truncated class file")
        value = self.data[self.offset]
        self.offset += 1
        return value

    def u2(self) -> int:
        if self.offset + 2 > len(self.data):
            raise ParseError("truncated class file")
        value = struct.unpack_from(">H", self.data, self.offset)[0]
        self.offset += 2
        return value

    def u4(self) -> int:
        if self.offset + 4 > len(self.data):
            raise ParseError("truncated class file")
        value = struct.unpack_from(">I", self.data, self.offset)[0]
        self.offset += 4
        return value

    def take(self, count: int) -> bytes:
        if count < 0 or self.offset + count > len(self.data):
            raise ParseError("truncated class file")
        value = self.data[self.offset : self.offset + count]
        self.offset += count
        return value

    def remaining(self) -> int:
        return len(self.data) - self.offset


class _Writer:
    __slots__ = ("buffer",)

    def __init__(self) -> None:
        self.buffer = bytearray()

    def u1(self, value: int) -> None:
        self.buffer.append(value & 0xFF)

    def u2(self, value: int) -> None:
        self.buffer.extend(struct.pack(">H", value & 0xFFFF))

    def u4(self, value: int) -> None:
        self.buffer.extend(struct.pack(">I", value & 0xFFFFFFFF))

    def raw(self, value: bytes) -> None:
        self.buffer.extend(value)

    def bytes(self) -> bytes:
        return bytes(self.buffer)


@dataclass(slots=True)
class Constant:
    tag: int
    a: int = 0
    b: int = 0
    raw: bytes = b""


@dataclass(slots=True)
class Attribute:
    name_index: int
    data: bytes


@dataclass(slots=True)
class Member:
    access_flags: int
    name_index: int
    descriptor_index: int
    attributes: list[Attribute] = field(default_factory=list)


@dataclass(slots=True)
class ClassPlan:
    field_renames: dict[str, str] = field(default_factory=dict)
    method_renames: dict[str, str] = field(default_factory=dict)

    @property
    def total(self) -> int:
        return len(self.field_renames) + len(self.method_renames)


class ClassFile:
    """A parsed class file whose unknown attributes are retained verbatim."""

    def __init__(
        self,
        *,
        minor: int,
        major: int,
        constants: list[Constant | None],
        access_flags: int,
        this_class: int,
        super_class: int,
        interfaces: list[int],
        fields: list[Member],
        methods: list[Member],
        attributes: list[Attribute],
    ) -> None:
        self.minor = minor
        self.major = major
        self.constants = constants
        self.access_flags = access_flags
        self.this_class = this_class
        self.super_class = super_class
        self.interfaces = interfaces
        self.fields = fields
        self.methods = methods
        self.attributes = attributes

    # ---------------------------------------------------------------- parsing

    @classmethod
    def parse(cls, data: bytes) -> "ClassFile":
        reader = _Reader(data)
        magic = reader.u4()
        if magic != MAGIC:
            raise ParseError(
                f"not a JVM class file (magic 0x{magic:08x} instead of 0xcafebabe)"
            )
        minor = reader.u2()
        major = reader.u2()

        count = reader.u2()
        constants: list[Constant | None] = [None] * count
        index = 1
        while index < count:
            tag = reader.u1()
            if tag == _CP_UTF8:
                constants[index] = Constant(tag, raw=reader.take(reader.u2()))
            elif tag in (_CP_INTEGER, _CP_FLOAT):
                constants[index] = Constant(tag, raw=reader.take(4))
            elif tag in (_CP_LONG, _CP_DOUBLE):
                constants[index] = Constant(tag, raw=reader.take(8))
                index += 1
                if index < count:
                    constants[index] = None
            elif tag in (
                _CP_CLASS,
                _CP_STRING,
                _CP_METHOD_TYPE,
                _CP_MODULE,
                _CP_PACKAGE,
            ):
                constants[index] = Constant(tag, a=reader.u2())
            elif tag in (
                _CP_FIELDREF,
                _CP_METHODREF,
                _CP_INTERFACE_METHODREF,
                _CP_NAME_AND_TYPE,
                _CP_DYNAMIC,
                _CP_INVOKE_DYNAMIC,
            ):
                constants[index] = Constant(tag, a=reader.u2(), b=reader.u2())
            elif tag == _CP_METHOD_HANDLE:
                constants[index] = Constant(tag, a=reader.u1(), b=reader.u2())
            else:
                raise ParseError(f"unknown constant-pool tag {tag} at index {index}")
            index += 1

        access_flags = reader.u2()
        this_class = reader.u2()
        super_class = reader.u2()
        interfaces = [reader.u2() for _ in range(reader.u2())]
        fields = _read_members(reader)
        methods = _read_members(reader)
        attributes = _read_attributes(reader)
        if reader.remaining() != 0:
            raise ParseError(
                f"trailing {reader.remaining()} byte(s) after the class file"
            )
        parsed = cls(
            minor=minor,
            major=major,
            constants=constants,
            access_flags=access_flags,
            this_class=this_class,
            super_class=super_class,
            interfaces=interfaces,
            fields=fields,
            methods=methods,
            attributes=attributes,
        )
        parsed.name  # validate the this_class link early
        return parsed

    # ---------------------------------------------------------------- writing

    def to_bytes(self) -> bytes:
        writer = _Writer()
        writer.u4(MAGIC)
        writer.u2(self.minor)
        writer.u2(self.major)
        writer.u2(len(self.constants))
        for entry in self.constants[1:]:
            if entry is None:
                continue
            writer.u1(entry.tag)
            if entry.tag == _CP_UTF8:
                writer.u2(len(entry.raw))
                writer.raw(entry.raw)
            elif entry.tag in (_CP_INTEGER, _CP_FLOAT):
                writer.raw(entry.raw)
            elif entry.tag in (_CP_LONG, _CP_DOUBLE):
                writer.raw(entry.raw)
            elif entry.tag in (
                _CP_CLASS,
                _CP_STRING,
                _CP_METHOD_TYPE,
                _CP_MODULE,
                _CP_PACKAGE,
            ):
                writer.u2(entry.a)
            elif entry.tag in (
                _CP_FIELDREF,
                _CP_METHODREF,
                _CP_INTERFACE_METHODREF,
                _CP_NAME_AND_TYPE,
                _CP_DYNAMIC,
                _CP_INVOKE_DYNAMIC,
            ):
                writer.u2(entry.a)
                writer.u2(entry.b)
            elif entry.tag == _CP_METHOD_HANDLE:
                writer.u1(entry.a)
                writer.u2(entry.b)
            else:  # pragma: no cover - parse() rejects unknown tags
                raise TransformError(f"cannot write constant-pool tag {entry.tag}")
        writer.u2(self.access_flags)
        writer.u2(self.this_class)
        writer.u2(self.super_class)
        writer.u2(len(self.interfaces))
        for interface in self.interfaces:
            writer.u2(interface)
        _write_members(writer, self.fields)
        _write_members(writer, self.methods)
        _write_attributes(writer, self.attributes)
        return writer.bytes()

    # --------------------------------------------------------------- accessors

    def _cp(self, index: int) -> Constant:
        if not 0 < index < len(self.constants):
            raise ParseError(f"constant-pool index {index} is out of range")
        entry = self.constants[index]
        if entry is None:
            raise ParseError(f"constant-pool index {index} is a reserved slot")
        return entry

    def utf8(self, index: int) -> str:
        entry = self._cp(index)
        if entry.tag != _CP_UTF8:
            raise ParseError(f"constant-pool index {index} is not Utf8")
        # Modified UTF-8 encodes supplementary characters as surrogate pairs;
        # surrogatepass lets us preserve them instead of failing.
        return entry.raw.decode("utf-8", "surrogatepass")

    def class_name(self, index: int) -> str:
        entry = self._cp(index)
        if entry.tag != _CP_CLASS:
            raise ParseError(f"constant-pool index {index} is not a Class")
        return self.utf8(entry.a)

    def attribute_name(self, attribute: Attribute) -> str:
        return self.utf8(attribute.name_index)

    @property
    def name(self) -> str:
        return self.class_name(self.this_class)

    def interface_names(self) -> tuple[str, ...]:
        return tuple(self.class_name(index) for index in self.interfaces)

    def attribute_names(self) -> frozenset[str]:
        return frozenset(self.attribute_name(attribute) for attribute in self.attributes)

    def member_names(self) -> set[str]:
        names = {self.utf8(member.name_index) for member in self.fields}
        names.update(self.utf8(member.name_index) for member in self.methods)
        return names

    def member_has_runtime_annotations(self, member: Member) -> bool:
        for attribute in member.attributes:
            name = self.attribute_name(attribute)
            if name.startswith(_MEMBER_ANNOTATION_PREFIXES):
                return True
        return False

    def add_utf8(self, text: str) -> int:
        raw = text.encode("utf-8")
        for index, entry in enumerate(self.constants):
            if (
                entry is not None
                and entry.tag == _CP_UTF8
                and entry.raw == raw
            ):
                return index
        self.constants.append(Constant(_CP_UTF8, raw=raw))
        return len(self.constants) - 1

    def add_name_and_type(self, name_index: int, descriptor_index: int) -> int:
        for index, entry in enumerate(self.constants):
            if (
                entry is not None
                and entry.tag == _CP_NAME_AND_TYPE
                and entry.a == name_index
                and entry.b == descriptor_index
            ):
                return index
        self.constants.append(
            Constant(_CP_NAME_AND_TYPE, a=name_index, b=descriptor_index)
        )
        return len(self.constants) - 1

    def add_attribute(self, name_index: int, data: bytes) -> Attribute:
        return Attribute(name_index, data)

    # ----------------------------------------------------------- name updates

    def rename_declarations(self, plan: ClassPlan) -> int:
        renamed = 0
        for member in self.fields:
            old = self.utf8(member.name_index)
            new = plan.field_renames.get(old)
            if new is not None:
                member.name_index = self.add_utf8(new)
                renamed += 1
        for member in self.methods:
            old = self.utf8(member.name_index)
            new = plan.method_renames.get(old)
            if new is not None:
                member.name_index = self.add_utf8(new)
                renamed += 1
        return renamed

    def rename_references(self, plans: Mapping[str, ClassPlan]) -> int:
        """Point member references at the generated names.

        References are resolved against the *declaring* class, not the class
        that contains the reference, so calls from nestmates and helper classes
        are updated too.  A shared ``NameAndType`` may also be used by a
        reference to another class, so we allocate a fresh ``NameAndType``
        instead of mutating the existing one in place.
        """

        renamed = 0
        original_length = len(self.constants)
        for index in range(1, original_length):
            entry = self.constants[index]
            if entry is None or entry.tag not in (
                _CP_FIELDREF,
                _CP_METHODREF,
                _CP_INTERFACE_METHODREF,
            ):
                continue
            if entry.a == 0 or entry.b == 0:
                continue
            referenced_class = self.class_name(entry.a)
            plan = plans.get(referenced_class)
            if plan is None:
                continue
            name_and_type = self._cp(entry.b)
            if name_and_type.tag != _CP_NAME_AND_TYPE:
                raise ParseError("member reference does not point at NameAndType")
            original = self.utf8(name_and_type.a)
            if entry.tag == _CP_FIELDREF:
                new = plan.field_renames.get(original)
            else:
                new = plan.method_renames.get(original)
            if new is None:
                continue
            entry.b = self.add_name_and_type(
                self.add_utf8(new), name_and_type.b
            )
            renamed += 1
        return renamed

    def rename_enclosing_method(
        self, plans: Mapping[str, ClassPlan]
    ) -> int:
        renamed = 0
        for attribute in self.attributes:
            if self.attribute_name(attribute) != "EnclosingMethod":
                continue
            if len(attribute.data) != 4:
                raise ParseError("malformed EnclosingMethod attribute")
            class_index, method_index = struct.unpack(
                ">HH", attribute.data
            )
            if method_index == 0:
                continue
            target = self.class_name(class_index)
            name_and_type = self._cp(method_index)
            if name_and_type.tag != _CP_NAME_AND_TYPE:
                raise ParseError("EnclosingMethod does not point at NameAndType")
            original = self.utf8(name_and_type.a)
            plan = plans.get(target)
            new = plan.method_renames.get(original) if plan else None
            if new is None:
                continue
            new_index = self.add_name_and_type(
                self.add_utf8(new), name_and_type.b
            )
            attribute.data = struct.pack(">HH", class_index, new_index)
            renamed += 1
        return renamed

    def rename_class_names(self, renames: Mapping[str, str]) -> int:
        """Rewrite ``CONSTANT_Class`` entries for renamed classes.

        Every reference in the constant pool (``this_class``, ``super_class``,
        interfaces, field/method owners, nestmates, annotations, stack-map
        entries) points at one of these constants, so updating them is enough
        for the JVM to resolve the new name.
        """

        if not renames:
            return 0
        renamed = 0
        original_length = len(self.constants)
        for index in range(1, original_length):
            entry = self.constants[index]
            if entry is None or entry.tag != _CP_CLASS:
                continue
            old = self.utf8(entry.a)
            new = renames.get(old)
            if new is None and "[" in old:
                rewritten = _rewrite_descriptor(old, renames)
                if rewritten != old:
                    new = rewritten
            if new is not None:
                entry.a = self.add_utf8(new)
                renamed += 1
        return renamed

    def rewrite_descriptors(self, renames: Mapping[str, str]) -> int:
        """Rewrite class names inside field/method descriptors and signatures."""

        if not renames:
            return 0
        renamed = 0

        def rewrite_index(index: int) -> tuple[int, int]:
            text = self.utf8(index)
            changed = _rewrite_descriptor(text, renames)
            if changed == text:
                return index, 0
            return self.add_utf8(changed), 1

        for member in (*self.fields, *self.methods):
            member.descriptor_index, count = rewrite_index(member.descriptor_index)
            renamed += count
            for attribute in member.attributes:
                if self.attribute_name(attribute) == "Signature":
                    attribute.data, count = _rewrite_signature_attribute(
                        attribute.data, self, renames
                    )
                    renamed += count

        for attribute in self.attributes:
            if self.attribute_name(attribute) == "Signature":
                attribute.data, count = _rewrite_signature_attribute(
                    attribute.data, self, renames
                )
                renamed += count

        original_length = len(self.constants)
        for index in range(1, original_length):
            entry = self.constants[index]
            if entry is None:
                continue
            if entry.tag == _CP_NAME_AND_TYPE:
                entry.b, count = rewrite_index(entry.b)
                renamed += count
            elif entry.tag == _CP_METHOD_TYPE:
                entry.a, count = rewrite_index(entry.a)
                renamed += count
        return renamed

    def rewrite_inner_class_names(self, renames: Mapping[str, str]) -> int:
        """Refresh ``InnerClasses`` simple names after a class rename."""

        if not renames:
            return 0
        generated = set(renames.values())
        renamed = 0
        for attribute in self.attributes:
            if self.attribute_name(attribute) != "InnerClasses":
                continue
            if len(attribute.data) < 2:
                raise ParseError("malformed InnerClasses attribute")
            count = struct.unpack(">H", attribute.data[:2])[0]
            if len(attribute.data) != 2 + count * 8:
                raise ParseError("malformed InnerClasses attribute")
            entries = []
            for index in range(count):
                offset = 2 + index * 8
                entries.append(
                    list(struct.unpack(">HHHH", attribute.data[offset : offset + 8]))
                )
            changed = False
            for entry in entries:
                inner_index, outer_index, name_index, flags = entry
                if inner_index == 0:
                    continue
                inner_name = self.class_name(inner_index)
                if inner_name not in generated:
                    continue
                simple = inner_name.rsplit("$", 1)[-1].rsplit("/", 1)[-1]
                entry[2] = self.add_utf8(simple)
                changed = True
            if changed:
                payload = struct.pack(">H", count)
                for entry in entries:
                    payload += struct.pack(">HHHH", *entry)
                attribute.data = payload
                renamed += 1
        return renamed

    def rename_debug_names(
        self,
        *,
        language: str,
        mapping,
        reserved: Iterable[str],
    ) -> int:
        """Rename LocalVariableTable/MethodParameters names.

        These names are metadata only; the JVM never resolves them at runtime.
        Renaming them makes decompiler output less useful without changing
        program behaviour.
        """

        preserved = set(reserved)
        renamed = 0
        for member in self.methods:
            method_name = self.utf8(member.name_index)
            namespace = f"{self.name}#{method_name}"
            local_names: dict[str, str] = {}
            for attribute in member.attributes:
                name = self.attribute_name(attribute)
                if name == "MethodParameters":
                    attribute.data, changed = _rename_method_parameters(
                        attribute.data,
                        self,
                        language,
                        namespace,
                        local_names,
                        preserved,
                        mapping,
                    )
                    renamed += changed
                elif name == "Code":
                    attribute.data, changed = _rename_code_debug(
                        attribute.data,
                        self,
                        language,
                        namespace,
                        local_names,
                        preserved,
                        mapping,
                    )
                    renamed += changed
        return renamed


# ------------------------------------------------------------------ attributes


def _read_attributes(reader: _Reader) -> list[Attribute]:
    attributes: list[Attribute] = []
    for _ in range(reader.u2()):
        name_index = reader.u2()
        length = reader.u4()
        attributes.append(Attribute(name_index, reader.take(length)))
    return attributes


def _write_attributes(writer: _Writer, attributes: list[Attribute]) -> None:
    writer.u2(len(attributes))
    for attribute in attributes:
        writer.u2(attribute.name_index)
        writer.u4(len(attribute.data))
        writer.raw(attribute.data)


def _read_members(reader: _Reader) -> list[Member]:
    members: list[Member] = []
    for _ in range(reader.u2()):
        access_flags = reader.u2()
        name_index = reader.u2()
        descriptor_index = reader.u2()
        members.append(
            Member(access_flags, name_index, descriptor_index, _read_attributes(reader))
        )
    return members


def _write_members(writer: _Writer, members: list[Member]) -> None:
    writer.u2(len(members))
    for member in members:
        writer.u2(member.access_flags)
        writer.u2(member.name_index)
        writer.u2(member.descriptor_index)
        _write_attributes(writer, member.attributes)


def _rename_method_parameters(
    data: bytes,
    class_file: ClassFile,
    language: str,
    namespace: str,
    local_names: dict[str, str],
    preserved: set[str],
    mapping,
) -> tuple[bytes, int]:
    reader = _Reader(data)
    count = reader.u1()
    entries = []
    for _ in range(count):
        name_index = reader.u2()
        flags = reader.u2()
        entries.append([name_index, flags])
    if reader.remaining() != 0:
        raise ParseError("malformed MethodParameters attribute")
    changed = 0
    for entry in entries:
        if entry[0] == 0:
            continue
        original = class_file.utf8(entry[0])
        generated = _local_name(
            language, namespace, original, preserved, local_names, mapping
        )
        if generated is not None:
            entry[0] = class_file.add_utf8(generated)
            changed += 1
    writer = _Writer()
    writer.u1(len(entries))
    for name_index, flags in entries:
        writer.u2(name_index)
        writer.u2(flags)
    return writer.bytes(), changed


def _rename_code_debug(
    data: bytes,
    class_file: ClassFile,
    language: str,
    namespace: str,
    local_names: dict[str, str],
    preserved: set[str],
    mapping,
) -> tuple[bytes, int]:
    reader = _Reader(data)
    max_stack = reader.u2()
    max_locals = reader.u2()
    code = reader.take(reader.u4())
    exception_table = [reader.take(8) for _ in range(reader.u2())]
    nested = _read_attributes(reader)
    if reader.remaining() != 0:
        raise ParseError("malformed Code attribute")
    changed = 0
    for attribute in nested:
        attr_name = class_file.attribute_name(attribute)
        if attr_name in ("LocalVariableTable", "LocalVariableTypeTable"):
            attribute.data, count = _rename_local_variable_table(
                attribute.data,
                class_file,
                language,
                namespace,
                local_names,
                preserved,
                mapping,
            )
            changed += count
    writer = _Writer()
    writer.u2(max_stack)
    writer.u2(max_locals)
    writer.u4(len(code))
    writer.raw(code)
    writer.u2(len(exception_table))
    for entry in exception_table:
        writer.raw(entry)
    _write_attributes(writer, nested)
    return writer.bytes(), changed


def _rename_local_variable_table(
    data: bytes,
    class_file: ClassFile,
    language: str,
    namespace: str,
    local_names: dict[str, str],
    preserved: set[str],
    mapping,
) -> tuple[bytes, int]:
    reader = _Reader(data)
    count = reader.u2()
    entries = []
    for _ in range(count):
        entries.append(list(struct.unpack(">HHHHH", reader.take(10))))
    if reader.remaining() != 0:
        raise ParseError("malformed local-variable table")
    changed = 0
    for entry in entries:
        name_index = entry[2]
        original = class_file.utf8(name_index)
        generated = _local_name(
            language, namespace, original, preserved, local_names, mapping
        )
        if generated is not None:
            entry[2] = class_file.add_utf8(generated)
            changed += 1
    writer = _Writer()
    writer.u2(len(entries))
    for entry in entries:
        writer.u2(entry[0])
        writer.u2(entry[1])
        writer.u2(entry[2])
        writer.u2(entry[3])
        writer.u2(entry[4])
    return writer.bytes(), changed


def _local_name(
    language: str,
    namespace: str,
    original: str,
    preserved: set[str],
    cache: dict[str, str],
    mapping,
) -> str | None:
    if (
        not original
        or original in preserved
        or original in {"this", "super"}
        or original.startswith("<")
        or original.startswith("$")
    ):
        return None
    if original in cache:
        return cache[original]
    generated = mapping.mangle(
        language=language,
        namespace=namespace,
        original=original,
        kind="local",
        reserved=preserved,
    )
    cache[original] = generated
    return generated


# ------------------------------------------------------------------- names


def _rewrite_descriptor(text: str, renames: Mapping[str, str]) -> str:
    """Replace class names in a JVM descriptor (``Lpkg/Name;``)."""

    if "L" not in text:
        return text
    output: list[str] = []
    changed = False
    index = 0
    while index < len(text):
        if text[index] == "L":
            end = text.find(";", index + 1)
            if end < 0:
                break
            name = text[index + 1 : end]
            new = renames.get(name, name)
            if new != name:
                changed = True
            output.append("L" + new + ";")
            index = end + 1
        else:
            output.append(text[index])
            index += 1
    return "".join(output) if changed else text


def _rewrite_signature(
    text: str, renames: Mapping[str, str]
) -> str:
    """Replace class names in a generic signature.

    Signatures use ``.`` between an outer and an inner class where descriptors
    use ``$``.  The mapper therefore looks up the ``$`` form and converts the
    replacement back to signature syntax.
    """

    if "L" not in text:
        return text
    output: list[str] = []
    changed = False
    index = 0
    while index < len(text):
        if text[index] == "L":
            end = index + 1
            while end < len(text) and text[end] not in ";<":
                end += 1
            name = text[index + 1 : end]
            lookup = name.replace(".", "$")
            new = renames.get(lookup)
            if new is not None:
                new = new.replace("$", ".")
                changed = True
            else:
                new = name
            output.append("L" + new)
            index = end
        else:
            output.append(text[index])
            index += 1
    return "".join(output) if changed else text


def _rewrite_signature_attribute(
    data: bytes, class_file: ClassFile, renames: Mapping[str, str]
) -> tuple[bytes, int]:
    if len(data) != 2:
        return data, 0
    index = struct.unpack(">H", data)[0]
    text = class_file.utf8(index)
    changed = _rewrite_signature(text, renames)
    if changed == text:
        return data, 0
    return struct.pack(">H", class_file.add_utf8(changed)), 1


_SYSTEM_CLASS_PREFIXES = (
    "java/",
    "javax/",
    "jdk/",
    "sun/",
    "com/sun/",
    "org/omg/",
    "org/w3c/",
)


def plan_class_names(
    class_files: Iterable[ClassFile],
    *,
    mapping,
    language: str = "java",
    preserve: Iterable[str] = (),
    mode: str = "package",
) -> dict[str, str]:
    """Return whole-program class renames for a closed-world Java build.

    Only classes present in the input set are considered.  Public classes are
    renamed only in ``all`` mode; ``package`` mode limits class renaming to
    package-private classes, which cannot be referenced from another package
    without reflection.  Serializable and record classes keep their names for
    the same reason member renaming is skipped for them.
    """

    preserve_names = set(preserve)
    classes = list(class_files)
    reserved = {class_file.name for class_file in classes}
    renames: dict[str, str] = {}
    for class_file in classes:
        name = class_file.name
        simple = name.rsplit("/", 1)[-1]
        if name.startswith(_SYSTEM_CLASS_PREFIXES):
            continue
        if name.endswith(("module-info", "package-info")):
            continue
        if simple in preserve_names or name in preserve_names:
            continue
        attributes = class_file.attribute_names()
        if "Record" in attributes:
            continue
        if "java/io/Serializable" in class_file.interface_names():
            continue
        if mode == "package" and class_file.access_flags & ACC_PUBLIC:
            continue
        renames[name] = mapping.mangle(
            language=language,
            namespace="java:classes",
            original=name,
            kind="class",
            reserved=reserved,
        )
    return renames


# --------------------------------------------------------------------- plans


def plan_class(
    class_file: ClassFile,
    *,
    mapping,
    language: str = "java",
    preserve: Iterable[str] = (),
) -> ClassPlan:
    """Decide which private members are safe to rename.

    The rules are intentionally conservative.  Anything that can be observed
    through reflection, serialization, or nestmate access is left alone.
    """

    plan = ClassPlan()
    attributes = class_file.attribute_names()
    if "Record" in attributes:
        return plan
    if "java/io/Serializable" in class_file.interface_names():
        return plan
    if class_file.name.endswith("module-info"):
        return plan

    preserve_names = set(preserve)
    preserve_names.update({"main", "this", "super"})
    reserved = class_file.member_names()
    reserved.update(preserve_names)

    non_private_fields = {
        class_file.utf8(member.name_index)
        for member in class_file.fields
        if not member.access_flags & ACC_PRIVATE
    }
    non_private_methods = {
        class_file.utf8(member.name_index)
        for member in class_file.methods
        if not member.access_flags & ACC_PRIVATE
    }

    for member in class_file.fields:
        if not member.access_flags & ACC_PRIVATE:
            continue
        original = class_file.utf8(member.name_index)
        if not _renameable_member(class_file, member, original, preserve_names):
            continue
        if original in non_private_fields:
            continue
        plan.field_renames[original] = mapping.mangle(
            language=language,
            namespace=class_file.name,
            original=original,
            kind="field",
            reserved=reserved,
        )

    for member in class_file.methods:
        if not member.access_flags & ACC_PRIVATE:
            continue
        if member.access_flags & ACC_NATIVE:
            continue
        original = class_file.utf8(member.name_index)
        if original in ("<init>", "<clinit>"):
            continue
        if not _renameable_member(class_file, member, original, preserve_names):
            continue
        if original in non_private_methods:
            continue
        plan.method_renames[original] = mapping.mangle(
            language=language,
            namespace=class_file.name,
            original=original,
            kind="method",
            reserved=reserved,
        )

    return plan


def _renameable_member(
    class_file: ClassFile,
    member: Member,
    name: str,
    preserve: set[str],
) -> bool:
    if not name or name in preserve:
        return False
    if name.startswith("<") or name.startswith("$"):
        return False
    return not class_file.member_has_runtime_annotations(member)


# ----------------------------------------------------------------------- jars


@dataclass(slots=True)
class JarEntry:
    info: zipfile.ZipInfo
    data: bytes = b""
    class_file: ClassFile | None = None


def read_jar(raw: bytes) -> list[JarEntry]:
    try:
        archive = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile as exc:
        raise ParseError(f"not a valid jar/zip archive: {exc}") from exc
    entries: list[JarEntry] = []
    with archive:
        for info in archive.infolist():
            payload = b"" if info.is_dir() else archive.read(info.filename)
            class_file = None
            if info.filename.endswith(".class") and not info.is_dir():
                try:
                    class_file = ClassFile.parse(payload)
                except ParseError as exc:
                    raise ParseError(f"{info.filename}: {exc}") from exc
            entries.append(JarEntry(info=info, data=payload, class_file=class_file))
    return entries


def write_jar(entries: list[JarEntry]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for entry in entries:
            info = zipfile.ZipInfo(entry.info.filename, entry.info.date_time)
            info.compress_type = entry.info.compress_type
            info.comment = entry.info.comment
            info.extra = entry.info.extra
            info.internal_attr = entry.info.internal_attr
            info.external_attr = entry.info.external_attr
            info.create_system = entry.info.create_system
            info.flag_bits = entry.info.flag_bits
            data = (
                entry.class_file.to_bytes()
                if entry.class_file is not None
                else entry.data
            )
            archive.writestr(info, data)
    return buffer.getvalue()
