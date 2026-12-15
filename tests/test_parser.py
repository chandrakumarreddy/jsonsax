"""Tests for the jsonsax streaming JSON parser."""

import json

import pytest

from jsonsax import ParseError, Parser, parse


def collect(text, *, chunk_size=None):
    """Parse *text* and return the ordered list of (event, *args) tuples.

    When *chunk_size* is given the input is fed in fixed-size slices to
    exercise the incremental path; otherwise it is fed all at once.
    """
    events = []
    parser = Parser()
    for name in ("start_object", "end_object", "start_array", "end_array"):
        parser.on(name, lambda path, _n=name: events.append((_n, path)))
    parser.on("key", lambda path, key: events.append(("key", path, key)))
    parser.on("value", lambda path, val: events.append(("value", path, val)))

    if chunk_size is None:
        parser.feed(text)
    else:
        for i in range(0, len(text), chunk_size):
            parser.feed(text[i : i + chunk_size])
    parser.close()
    return events


# --------------------------------------------------------------------------- #
# Scalars
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "text, expected",
    [
        ('"hello"', "hello"),
        ('"with \\"quotes\\" and \\n"', 'with "quotes" and \n'),
        ('"unicode \\u0041\\u00e9"', "unicode Aé"),
        ("42", 42),
        ("-17", -17),
        ("3.14", 3.14),
        ("-2.5e3", -2500.0),
        ("true", True),
        ("false", False),
        ("null", None),
    ],
)
def test_top_level_scalars(text, expected):
    assert collect(text) == [("value", "$", expected)]


# --------------------------------------------------------------------------- #
# Structure + paths
# --------------------------------------------------------------------------- #
def test_object_events_and_paths():
    events = collect('{"a": 1, "b": "x"}')
    assert events == [
        ("start_object", "$"),
        ("key", "$.a", "a"),
        ("value", "$.a", 1),
        ("key", "$.b", "b"),
        ("value", "$.b", "x"),
        ("end_object", "$"),
    ]


def test_array_indices_in_path():
    events = collect('["a", "b", "c"]')
    assert events == [
        ("start_array", "$"),
        ("value", "$[0]", "a"),
        ("value", "$[1]", "b"),
        ("value", "$[2]", "c"),
        ("end_array", "$"),
    ]


def test_nested_paths():
    events = collect('{"items": [{"id": 1}, {"id": 2}]}')
    assert ("value", "$.items[0].id", 1) in events
    assert ("value", "$.items[1].id", 2) in events
    # end events point at the container itself, not its last child.
    assert ("end_array", "$.items") in events
    assert ("end_object", "$") in events


def test_empty_containers():
    assert collect("{}") == [("start_object", "$"), ("end_object", "$")]
    assert collect("[]") == [("start_array", "$"), ("end_array", "$")]


# --------------------------------------------------------------------------- #
# Incremental feeding
# --------------------------------------------------------------------------- #
DOC = '{"title": "RAG", "tags": ["ai", "search"], "score": 9.5, "ok": true, "x": null}'


@pytest.mark.parametrize("chunk_size", [1, 2, 3, 5, 7, 13])
def test_chunked_matches_whole(chunk_size):
    assert collect(DOC, chunk_size=chunk_size) == collect(DOC)


def test_split_inside_unicode_escape():
    # Feed one char at a time so the \uXXXX escape spans several feeds.
    assert collect('"\\u0041"', chunk_size=1) == [("value", "$", "A")]


# --------------------------------------------------------------------------- #
# Equivalence with the stdlib for a realistic document
# --------------------------------------------------------------------------- #
def test_reconstructs_like_json_loads():
    text = json.dumps(
        {"a": [1, 2, {"b": "x", "c": [True, None]}], "d": -3.5, "e": "héllo"}
    )
    values = {}
    p = Parser()
    p.on("value", lambda path, v: values.__setitem__(path, v))
    p.feed(text)
    p.close()
    assert values["$.a[0]"] == 1
    assert values["$.a[2].b"] == "x"
    assert values["$.a[2].c[1]"] is None
    assert values["$.d"] == -3.5
    assert values["$.e"] == "héllo"


# --------------------------------------------------------------------------- #
# Error handling
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "bad",
    [
        '{"a": 1,}',   # trailing comma in object
        "[1,]",        # trailing comma in array
        "{,}",         # comma without a pair
        "[,]",         # comma without a value
        '{"a" 1}',     # missing colon
        "123 456",     # trailing data
        '{"a": 1',     # unclosed object
        "[1, 2",       # unclosed array
        '"unterminated',  # unterminated string
        "",            # empty input
        '{"a": }',     # missing value
        '"\\x"',       # invalid escape
    ],
)
def test_rejects_malformed(bad):
    with pytest.raises(ParseError):
        parse(bad)


def test_unknown_event_rejected():
    with pytest.raises(ValueError):
        Parser().on("not_an_event", lambda *a: None)


def test_feed_after_close_rejected():
    p = parse("1")
    assert p.closed
    with pytest.raises(ParseError):
        p.feed("2")


def test_on_returns_self_for_chaining():
    p = Parser()
    assert p.on("value", lambda *a: None) is p


def test_parse_returns_parser():
    seen = []
    p = parse('{"k": "v"}', key=lambda path, k: seen.append(k))
    assert isinstance(p, Parser)
    assert seen == ["k"]
