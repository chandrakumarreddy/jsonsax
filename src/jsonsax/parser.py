"""Core streaming JSON parser implementation.

See :mod:`jsonsax` for the public API and usage examples.
"""

from __future__ import annotations

from typing import Any, Callable, Optional

__all__ = ["EVENTS", "Callback", "ParseError", "Parser", "parse"]

# Event names fired through callbacks.
EVENTS = (
    "start_object",  # callback(path)
    "end_object",    # callback(path)
    "start_array",   # callback(path)
    "end_array",     # callback(path)
    "key",           # callback(path, key)
    "value",         # callback(path, value)  -> str | int | float | bool | None
)

#: Signature of an event callback. Receives the JSONPath-style location plus,
#: for ``key``/``value`` events, the parsed key or scalar.
Callback = Callable[..., None]


class ParseError(ValueError):
    """Raised when the input is not well-formed JSON."""


# Internal parse-state constants.
_VALUE = "value"            # expecting a value (top level or after ':' / array ',')
_DONE = "done"              # a complete top-level value has been parsed
_OBJ_FIRST = "obj_first"    # just after '{' - expecting a key or '}'
_OBJ_KEY = "obj_key"        # after ',' in object - a key is required (no '}')
_OBJ_COLON = "obj_colon"    # after a key - expecting ':'
_OBJ_NEXT = "obj_next"      # after a value - expecting ',' or '}'
_ARR_FIRST = "arr_first"    # just after '[' - expecting a value or ']'
_ARR_NEXT = "arr_next"      # after a value - expecting ',' or ']'

# States in which a fresh value may legally begin.
_VALUE_STATES = (_VALUE, _ARR_FIRST)

_WHITESPACE = " \t\n\r"
_NUMBER_CHARS = "0123456789+-.eE"
_ESCAPES = {
    '"': '"', "\\": "\\", "/": "/",
    "b": "\b", "f": "\f", "n": "\n",
    "r": "\r", "t": "\t",
}
_LITERALS = {"true": True, "false": False, "null": None}


class Parser:
    """Incremental, callback-driven JSON parser.

    Feed it text with :meth:`feed` as it arrives, register handlers with
    :meth:`on`, and call :meth:`close` once the stream ends to confirm the
    document was complete.
    """

    # pylint: disable=too-many-instance-attributes
    # The instance attributes together form one tokenizer state machine; they
    # are cohesive rather than incidental.

    def __init__(self) -> None:
        self._handlers: dict[str, list[Callback]] = {e: [] for e in EVENTS}

        # Parser state machine.
        self._state = _VALUE
        # Stack of containers we're inside. Each frame is either:
        #   ["object", current_key_or_None]
        #   ["array", current_index]
        self._stack: list[list[Any]] = []

        # Token accumulation buffers.
        self._buf = ""                 # leftover, not-yet-consumed input
        self._in_string = False
        self._string_chars: list[str] = []
        self._escape = False
        self._unicode: Optional[str] = None  # accumulating \uXXXX digits
        self._string_is_key = False

        self._in_number = False
        self._number_chars: list[str] = []

        self._in_literal = False       # true/false/null
        self._literal_chars: list[str] = []

        self._closed = False

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #
    def on(self, event: str, callback: Callback) -> "Parser":
        """Register *callback* for *event*. Returns ``self`` for chaining."""
        if event not in self._handlers:
            raise ValueError(
                f"Unknown event {event!r}. Valid events: {', '.join(EVENTS)}"
            )
        self._handlers[event].append(callback)
        return self

    def feed(self, chunk: str) -> None:
        """Feed a chunk of JSON text into the parser, firing any events."""
        if self._closed:
            raise ParseError("Cannot feed() a closed parser.")
        if not chunk:
            return
        self._buf += chunk
        self._consume()

    def close(self) -> None:
        """Signal end of input and finalize any pending token.

        Raises :class:`ParseError` if the document is incomplete (e.g. an
        unterminated string or an unclosed container).
        """
        if self._closed:
            return

        # A trailing number/literal at EOF must be flushed since its end is
        # otherwise only detected by the following delimiter.
        if self._in_number:
            self._emit_number()
        elif self._in_literal:
            self._emit_literal()

        # Skip trailing whitespace.
        rest = self._buf.lstrip(_WHITESPACE)
        self._buf = ""

        if self._in_string:
            raise ParseError("Unexpected end of input: unterminated string.")
        if rest:
            raise ParseError(f"Trailing data after JSON value: {rest!r}")
        if self._stack:
            raise ParseError("Unexpected end of input: unclosed container.")
        if self._state in _VALUE_STATES:
            raise ParseError("Unexpected end of input: no value parsed.")

        self._closed = True

    @property
    def closed(self) -> bool:
        """Whether :meth:`close` has been called and validated successfully."""
        return self._closed

    # ------------------------------------------------------------------ #
    # Event dispatch
    # ------------------------------------------------------------------ #
    def _fire(self, event: str, *args: Any) -> None:
        for callback in self._handlers[event]:
            callback(*args)

    def _path(self) -> str:
        """Build a dotted/bracketed path describing the current location."""
        parts: list[str] = ["$"]
        for kind, marker in self._stack:
            if kind == "object":
                parts.append(f".{marker}" if marker is not None else "")
            else:  # array
                parts.append(f"[{marker}]")
        return "".join(parts)

    # ------------------------------------------------------------------ #
    # Core consume loop
    # ------------------------------------------------------------------ #
    def _consume(self) -> None:
        i = 0
        buf = self._buf
        n = len(buf)

        while i < n:
            ch = buf[i]

            if self._in_string:
                i = self._consume_string(buf, i, n)
                # _consume_string returns the index after the closing quote, or
                # n if the string is not yet complete.
                if self._in_string:
                    # Ran out of input mid-string; nothing left to buffer here.
                    self._buf = ""
                    return
                continue

            if self._in_number:
                if ch in _NUMBER_CHARS:
                    self._number_chars.append(ch)
                    i += 1
                    continue
                # Number terminated by a non-number char; reprocess it below.
                self._emit_number()
                continue

            if self._in_literal:
                if ch.isalpha():
                    self._literal_chars.append(ch)
                    i += 1
                    continue
                self._emit_literal()
                continue

            if ch in _WHITESPACE:
                i += 1
                continue

            i = self._consume_token(ch, i)

        self._buf = ""

    def _consume_string(self, buf: str, i: int, n: int) -> int:
        """Consume string content starting at *i*. Returns the next index."""
        while i < n:
            ch = buf[i]
            i += 1

            if self._escape:
                self._escape = False
                if ch == "u":
                    self._unicode = ""
                elif ch in _ESCAPES:
                    self._string_chars.append(_ESCAPES[ch])
                else:
                    raise ParseError(f"Invalid escape sequence: \\{ch}")
                continue

            if self._unicode is not None:
                self._unicode += ch
                if len(self._unicode) == 4:
                    try:
                        self._string_chars.append(chr(int(self._unicode, 16)))
                    except ValueError as exc:
                        raise ParseError(
                            f"Invalid unicode escape: \\u{self._unicode}"
                        ) from exc
                    self._unicode = None
                continue

            if ch == "\\":
                self._escape = True
                continue

            if ch == '"':
                self._in_string = False
                value = "".join(self._string_chars)
                self._string_chars = []
                self._finish_string(value)
                return i

            self._string_chars.append(ch)

        # Reached end of buffer without a closing quote.
        return i

    def _consume_token(self, ch: str, i: int) -> int:
        """Handle a structural char or the start of a scalar. Returns next ``i``."""
        if ch == "{":
            self._expect_value_position()
            self._fire("start_object", self._path())
            self._stack.append(["object", None])
            self._state = _OBJ_FIRST
            return i + 1

        if ch == "}":
            if self._state not in (_OBJ_FIRST, _OBJ_NEXT) or not self._stack:
                raise ParseError("Unexpected '}'.")
            self._pop_container("object", "end_object")
            return i + 1

        if ch == "[":
            self._expect_value_position()
            self._fire("start_array", self._path())
            self._stack.append(["array", 0])
            self._state = _ARR_FIRST  # expect a value or, immediately, ']'
            return i + 1

        if ch == "]":
            if self._state not in (_ARR_FIRST, _ARR_NEXT) or not self._stack:
                raise ParseError("Unexpected ']'.")
            self._pop_container("array", "end_array")
            return i + 1

        if ch == ",":
            if self._state == _OBJ_NEXT:
                self._state = _OBJ_KEY
            elif self._state == _ARR_NEXT:
                self._stack[-1][1] += 1  # advance index
                self._state = _VALUE
            else:
                raise ParseError("Unexpected ','.")
            return i + 1

        if ch == ":":
            if self._state != _OBJ_COLON:
                raise ParseError("Unexpected ':'.")
            self._state = _VALUE
            return i + 1

        if ch == '"':
            # Start of a string (either a key or a value).
            if self._state in (_OBJ_FIRST, _OBJ_KEY):
                self._string_is_key = True
            else:
                self._expect_value_position()
                self._string_is_key = False
            self._in_string = True
            self._string_chars = []
            return i + 1

        if ch in "-0123456789":
            self._expect_value_position()
            self._in_number = True
            self._number_chars = [ch]
            return i + 1

        if ch in "tfn":  # true / false / null
            self._expect_value_position()
            self._in_literal = True
            self._literal_chars = [ch]
            return i + 1

        raise ParseError(f"Unexpected character: {ch!r}")

    # ------------------------------------------------------------------ #
    # Token finalizers
    # ------------------------------------------------------------------ #
    def _expect_value_position(self) -> None:
        """Guard: the parser must currently be expecting a value."""
        if self._state not in _VALUE_STATES:
            raise ParseError(f"Unexpected value (parser state: {self._state}).")

    def _finish_string(self, value: str) -> None:
        if self._string_is_key:
            self._stack[-1][1] = value  # record current key on the frame
            self._fire("key", self._path(), value)
            self._state = _OBJ_COLON
        else:
            self._fire("value", self._path(), value)
            self._after_value()

    def _emit_number(self) -> None:
        text = "".join(self._number_chars)
        self._in_number = False
        self._number_chars = []
        try:
            value: Any = int(text)
        except ValueError:
            try:
                value = float(text)
            except ValueError as exc:
                raise ParseError(f"Invalid number: {text!r}") from exc
        self._fire("value", self._path(), value)
        self._after_value()

    def _emit_literal(self) -> None:
        text = "".join(self._literal_chars)
        self._in_literal = False
        self._literal_chars = []
        if text not in _LITERALS:
            raise ParseError(f"Invalid literal: {text!r}")
        self._fire("value", self._path(), _LITERALS[text])
        self._after_value()

    def _after_value(self) -> None:
        """Advance state after a scalar value has been emitted."""
        if not self._stack:
            self._state = _DONE
            return
        kind = self._stack[-1][0]
        self._state = _OBJ_NEXT if kind == "object" else _ARR_NEXT

    def _pop_container(self, kind: str, end_event: str) -> None:
        # Pop first so the path points at the container itself (via the parent's
        # key/index) rather than at the container's last child.
        frame = self._stack.pop()
        if frame[0] != kind:
            raise ParseError(f"Mismatched container close for {kind!r}.")
        self._fire(end_event, self._path())
        if not self._stack:
            self._state = _DONE
        else:
            parent_kind = self._stack[-1][0]
            self._state = _OBJ_NEXT if parent_kind == "object" else _ARR_NEXT


def parse(text: str, **handlers: Callback) -> Parser:
    """Parse a complete string in one call, wiring handlers by event name.

    Example::

        parse('{"a": 1}', value=lambda path, v: print(path, v))
    """
    parser = Parser()
    for event, callback in handlers.items():
        parser.on(event, callback)
    parser.feed(text)
    parser.close()
    return parser
