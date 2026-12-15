"""Command-line demo: ``python -m jsonsax``.

Reads JSON from stdin (or a default sample), feeds it to the parser one
character at a time, and prints each structural event with its path.
"""

from __future__ import annotations

import sys

from .parser import Parser

_SAMPLE = '{"title": "RAG", "tags": ["ai", "search"], "score": 9.5, "ok": true}'


def main(argv: list[str] | None = None) -> int:
    """Run the streaming demo. Returns a process exit code."""
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0

    # Read from stdin when piped, otherwise use the built-in sample.
    document = _SAMPLE if sys.stdin.isatty() else sys.stdin.read()

    parser = Parser()
    parser.on("start_object", lambda path: print(f"{path:24} {{"))
    parser.on("end_object", lambda path: print(f"{path:24} }}"))
    parser.on("start_array", lambda path: print(f"{path:24} ["))
    parser.on("end_array", lambda path: print(f"{path:24} ]"))
    parser.on("key", lambda path, key: print(f"{path:24} key={key!r}"))
    parser.on("value", lambda path, val: print(f"{path:24} value={val!r}"))

    for char in document:
        parser.feed(char)
    parser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
