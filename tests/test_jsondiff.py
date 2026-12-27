from __future__ import annotations

import pytest

from hookreel.jsondiff import Change, diff, parse_json


def test_identical_shapes_have_no_changes() -> None:
    a = {"id": "a", "data": {"amount": 1, "tags": ["x"]}}
    b = {"data": {"tags": ["y", "z"], "amount": 2}, "id": "b"}
    assert diff(a, b) == []


def test_added_and_removed_report_the_topmost_path() -> None:
    a = {"data": {"old": 1}}
    b = {"data": {"new": {"nested": True}}}
    assert diff(a, b) == [
        Change("data.old", "removed", "number", None),
        Change("data.new", "added", None, "object"),
    ]


@pytest.mark.parametrize(
    ("a", "b", "before", "after"),
    [
        ("1", 1, "string", "number"),
        (None, {"id": 1}, "null", "object"),
        ([1], {"id": 1}, "array", "object"),
        (True, 1, "boolean", "number"),
    ],
)
def test_type_changes(a: object, b: object, before: str, after: str) -> None:
    assert diff({"v": a}, {"v": b}, values=True) == [Change("v", "type-changed", before, after)]


def test_integer_and_float_are_both_numbers() -> None:
    assert diff({"v": 1}, {"v": 1.5}) == []


def test_value_changes_only_when_requested() -> None:
    a, b = {"status": "open", "n": 1}, {"status": "paid", "n": 1}
    assert diff(a, b) == []
    assert diff(a, b, values=True) == [Change("status", "value-changed", "open", "paid")]


def test_array_elements_are_merged_into_one_shape() -> None:
    a = {"lines": [{"id": 1}, {"id": 2, "note": "x"}]}
    b = {"lines": [{"id": 1, "note": "x"}]}
    assert diff(a, b) == []


def test_changes_inside_arrays_of_objects() -> None:
    a = {"data": {"lines": [{"amount": 1, "tax": {"rate": 1}}]}}
    b = {"data": {"lines": [{"amount": "1", "tax": {}}, {"amount": "2", "sku": "s"}]}}
    assert diff(a, b) == [
        Change("data.lines[].amount", "type-changed", "number", "string"),
        Change("data.lines[].tax.rate", "removed", "number", None),
        Change("data.lines[].sku", "added", None, "string"),
    ]


def test_mixed_element_types_are_reported_as_a_union() -> None:
    assert diff([1], [1, None, "x"]) == [
        Change("[]", "type-changed", "number", "string | number | null")
    ]


def test_shared_object_shape_is_compared_when_nullability_changes() -> None:
    assert diff([{"a": 1}], [None, {"b": 1}]) == [
        Change("[]", "type-changed", "object", "object | null"),
        Change("[].a", "removed", "number", None),
        Change("[].b", "added", None, "number"),
    ]


def test_nested_arrays() -> None:
    assert diff([[1]], [[], ["x"]]) == [Change("[][]", "type-changed", "number", "string")]


@pytest.mark.parametrize(("a", "b"), [([], []), ([], [{"id": 1}]), ([1, 2], [])])
def test_empty_array_matches_any_array(a: object, b: object) -> None:
    assert diff({"items": a}, {"items": b}, values=True) == []


def test_values_in_arrays_are_compared_only_when_unambiguous() -> None:
    assert diff([{"n": 1}], [{"n": 2}], values=True) == [Change("[].n", "value-changed", 1, 2)]
    assert diff([{"n": 1}], [{"n": 1}, {"n": 2}], values=True) == []


def test_root_scalars() -> None:
    assert diff(1, 1) == []
    assert diff(1, 2, values=True) == [Change("$", "value-changed", 1, 2)]
    assert diff(1, "1") == [Change("$", "type-changed", "number", "string")]


def test_root_array_of_objects() -> None:
    assert diff([{"id": 1}], [{"id": "1"}]) == [Change("[].id", "type-changed", "number", "string")]


def test_ambiguous_keys_are_quoted() -> None:
    a: dict[str, object] = {"m": {}}
    b = {"m": {"a.b": 1, "": 1, "\x1b": 1, "naïve": 1}}
    assert [change.path for change in diff(a, b)] == [
        'm["a.b"]',
        'm[""]',
        'm["\\u001b"]',
        "m.naïve",
    ]


@pytest.mark.parametrize("body", [b"", b"a=1", b"\xff\xfe\xff", b"NaN", b"[" * 200_000])
def test_parse_json_rejects_invalid_bodies(body: bytes) -> None:
    with pytest.raises(ValueError):
        parse_json(body)


def test_parse_json_reads_utf8() -> None:
    assert parse_json('{"name": "Zoë"}'.encode()) == {"name": "Zoë"}
