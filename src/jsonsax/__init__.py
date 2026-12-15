"""jsonsax - a lightweight streaming JSON parser.

Processes JSON incrementally as characters arrive, firing callbacks for each
structural event - similar to how a SAX parser works with XML. Instead of
buffering a whole document and parsing it at the end, you :meth:`~jsonsax.Parser.feed`
chunks as they stream in and react to events immediately.

Perfect for:
    - Reacting to LLM token streams that emit JSON (structured outputs).
    - Parsing JSON payloads larger than memory.
    - Acting on early fields before the rest of the document arrives.

Example::

    from jsonsax import Parser

    parser = Parser()
    parser.on("value", lambda path, val: print(path, "=", val))
    for chunk in stream:
        parser.feed(chunk)
    parser.close()
"""

from __future__ import annotations

from .parser import EVENTS, Callback, ParseError, Parser, parse

__all__ = ["EVENTS", "Callback", "ParseError", "Parser", "parse", "__version__"]

__version__ = "0.1.0"
