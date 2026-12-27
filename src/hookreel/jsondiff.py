"""Structural comparison of two JSON documents."""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Literal, NoReturn

Scalar = str | int | float | bool | None
ChangeKind = Literal["added", "removed", "type-changed", "value-changed"]

ROOT_PATH = "$"

_KIND_ORDER = ("object", "array", "string", "number", "boolean", "null")
_RESERVED_IN_PATH = frozenset('.[]"')


@dataclass(frozen=True)
class Change:
    """One difference between two documents.

    ``before`` and ``after`` hold type names, except for ``value-changed`` where they hold the
    scalar values. The side on which an added or removed path does not exist is ``None``.
    """

    path: str
    change: ChangeKind
    before: Scalar
    after: Scalar


@dataclass
class _Shape:
    """Everything observed at one path, merged over all array elements that reach it."""

    kinds: set[str] = field(default_factory=set)
    fields: dict[str, _Shape] = field(default_factory=dict)
    items: _Shape | None = None
    scalars: list[Scalar] = field(default_factory=list)

    def observe(self, value: object) -> None:
        if isinstance(value, dict):
            self.kinds.add("object")
            for key, child in value.items():
                self.fields.setdefault(key, _Shape()).observe(child)
        elif isinstance(value, list):
            self.kinds.add("array")
            for element in value:
                if self.items is None:
                    self.items = _Shape()
                self.items.observe(element)
        elif value is None or isinstance(value, (str, int, float)):
            self.kinds.add(_scalar_kind(value))
            self.scalars.append(value)
        else:
            raise TypeError(f"not a JSON value: {type(value).__name__}")

    def describe(self) -> str:
        return " | ".join(kind for kind in _KIND_ORDER if kind in self.kinds)


def parse_json(body: bytes) -> object:
    """Parse a request body. Raises ``ValueError`` when it is not standard JSON."""
    try:
        parsed: object = json.loads(body, parse_constant=_reject_constant)
    except RecursionError as error:
        raise ValueError("JSON is nested too deeply") from error
    return parsed


def diff(a: object, b: object, *, values: bool = False) -> list[Change]:
    """Compare two parsed JSON documents.

    Array elements are merged into one shape per array, so length and order do not matter. An empty
    array says nothing about its elements and therefore matches any other array. With ``values``,
    scalars are compared where each document has exactly one value at the path.
    """
    before, after = _Shape(), _Shape()
    try:
        before.observe(a)
        after.observe(b)
        return list(_compare(before, after, "", values))
    except RecursionError as error:
        raise ValueError("JSON is nested too deeply") from error


def _compare(a: _Shape, b: _Shape, path: str, values: bool) -> Iterator[Change]:
    if a.kinds != b.kinds:
        yield Change(path or ROOT_PATH, "type-changed", a.describe(), b.describe())
    elif values and len(a.scalars) == 1 and len(b.scalars) == 1 and a.scalars[0] != b.scalars[0]:
        yield Change(path or ROOT_PATH, "value-changed", a.scalars[0], b.scalars[0])

    if "object" in a.kinds and "object" in b.kinds:
        for key, child in a.fields.items():
            child_path = _join(path, key)
            other = b.fields.get(key)
            if other is None:
                yield Change(child_path, "removed", child.describe(), None)
            else:
                yield from _compare(child, other, child_path, values)
        for key, child in b.fields.items():
            if key not in a.fields:
                yield Change(_join(path, key), "added", None, child.describe())

    if a.items is not None and b.items is not None:
        yield from _compare(a.items, b.items, f"{path}[]", values)


def _join(path: str, key: str) -> str:
    """Append a key, quoting it when it would make the dotted path ambiguous or unprintable."""
    if not key or not key.isprintable() or " " in key or _RESERVED_IN_PATH & set(key):
        return f"{path}[{json.dumps(key)}]"
    return f"{path}.{key}" if path else key


def _scalar_kind(value: Scalar) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    return "string" if isinstance(value, str) else "number"


def _reject_constant(name: str) -> NoReturn:
    raise ValueError(f"{name} is not valid JSON")
