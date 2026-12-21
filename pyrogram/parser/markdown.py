#  Pyrogram - Telegram MTProto API Client Library for Python
#  Copyright (C) 2017-present Dan <https://github.com/delivrance>
#
#  This file is part of Pyrogram.
#
#  Pyrogram is free software: you can redistribute it and/or modify
#  it under the terms of the GNU Lesser General Public License as published
#  by the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.
#
#  Pyrogram is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU Lesser General Public License for more details.
#
#  You should have received a copy of the GNU Lesser General Public License
#  along with Pyrogram.  If not, see <http://www.gnu.org/licenses/>.

import html
import re
import urllib.parse
from typing import Optional

import pyrogram
from pyrogram.enums import MessageEntityType
from . import utils
from .html import HTML

BOLD_DELIM = "**"
ITALIC_DELIM = "__"
UNDERLINE_DELIM = "--"
STRIKE_DELIM = "~~"
SPOILER_DELIM = "||"
CODE_DELIM = "`"
PRE_DELIM = "```"

# Paired delimiters other than code, in the order they are tried at one position
SIMPLE_DELIMS = (
    (STRIKE_DELIM, "s"),
    (UNDERLINE_DELIM, "u"),
    (ITALIC_DELIM, "i"),
    (BOLD_DELIM, "b"),
    (SPOILER_DELIM, "spoiler"),
)

QUOTE_DELIM = ">"
EXPANDABLE_QUOTE_DELIM = "**>"
QUOTE_MARKERS = (
    (EXPANDABLE_QUOTE_DELIM, True),
    ("**&gt;", True),
    (QUOTE_DELIM, False),
    ("&gt;", False),
)

ESCAPE_CHAR = "\\"
# In plain text a backslash before one of these characters always makes it literal text
ESCAPABLE = frozenset("\\`[]>!")
# A backslash before one of these is an escape only next to the same character, where it breaks up a delimiter
PAIRED_ESCAPABLE = frozenset("*_~|-")
# A backslash before one of these is an escape only right after a "]", where it stops a link
LINK_ESCAPABLE = frozenset("()")
# Inside code spans and pre blocks only these characters can be escaped
CODE_ESCAPABLE = frozenset("\\`>")
# Inside a link url only these characters can be escaped
URL_ESCAPABLE = frozenset("\\()")
# Strict mode escapes the text as HTML first, which turns ">" into this
ESCAPED_GT = "&gt;"

OPENING_TAG = "<{}>"
CLOSING_TAG = "</{}>"

# HTML written in the default mode, and the blockquote tags added for quotes, are passed through unchanged
# An unquoted "<" ends the attempt, which keeps a run of "<" that never closes linear to scan
HTML_TAG_RE = re.compile(r"""<(/?)([A-Za-z][^\s/<>]*)(?:\s(?:[^<>"']|"[^"]*"|'[^']*')*)?/?>""")
# The content of these HTML elements is passed through unchanged as well
RAW_HTML_CLOSERS = {
    "pre": re.compile(r"</pre\s*>", re.IGNORECASE),
    "code": re.compile(r"</code\s*>", re.IGNORECASE),
}

# Kinds of the characters laid out by unparse
TAG, TEXT, CODE = range(3)


def _escape_length(text: str, i: int, escapable) -> int:
    """Return the length of the backslash escape at *i*, or 0 when there is none."""
    if text[i] != ESCAPE_CHAR or i + 1 >= len(text):
        return 0

    if text[i + 1] in escapable:
        return 2

    if QUOTE_DELIM in escapable and text.startswith(ESCAPED_GT, i + 1):
        return 1 + len(ESCAPED_GT)

    return 0


def _text_escape_length(text: str, i: int) -> int:
    """Return the length of the backslash escape at *i* in plain text, or 0 when there is none.

    A backslash before ``* _ ~ | -`` escapes only when the same character, escaped or not, is right next to it, and
    one before ``(`` or ``)`` only right after a ``]``. Elsewhere such a backslash is kept, so text like ``¯\\_(ツ)_/¯``
    reads as written.
    """
    if text[i] != ESCAPE_CHAR or i + 1 >= len(text):
        return 0

    char = text[i + 1]

    if char in PAIRED_ESCAPABLE:
        paired = (
            (i and text[i - 1] == char)
            or text.startswith(char, i + 2)
            or text.startswith(ESCAPE_CHAR + char, i + 2)
        )
        return 2 if paired else 0

    if char in LINK_ESCAPABLE:
        return 2 if i and text[i - 1] == "]" else 0

    return _escape_length(text, i, ESCAPABLE)


def _html_end(text: str, i: int) -> Optional[int]:
    """Return the index after the HTML tag at *i*, or after the whole element for ``<pre>`` and ``<code>``."""
    match = HTML_TAG_RE.match(text, i)

    if match is None:
        return None

    closer = None if match.group(1) else RAW_HTML_CLOSERS.get(match.group(2).lower())

    if closer is not None:
        closing = closer.search(text, match.end())

        if closing is not None:
            return closing.end()

    return match.end()


def _unescape(text: str, escapable) -> str:
    out = []
    i = 0

    while i < len(text):
        length = _escape_length(text, i, escapable)

        if length:
            out.append(text[i + 1:i + length])
            i += length
        else:
            out.append(text[i])
            i += 1

    return "".join(out)


def _find_closer(text: str, delim: str, start: int, stop: int) -> int:
    i = start

    while i < stop:
        length = _escape_length(text, i, CODE_ESCAPABLE)

        if length:
            i += length
        elif text.startswith(delim, i):
            return i
        else:
            i += 1

    return -1


def _fence_count(line: str) -> int:
    """Count the code fences on a line, leaving out escaped backticks."""
    count = 0
    i = 0

    while i < len(line):
        length = _escape_length(line, i, CODE_ESCAPABLE)

        if length:
            i += length
        elif line.startswith(PRE_DELIM, i):
            count += 1
            i += len(PRE_DELIM)
        else:
            i += 1

    return count


def _fixed_width(text: str, i: int):
    """Return ``(end, markup)`` for the code span or pre block opening at *i*, or None when it is never closed."""
    if text.startswith(PRE_DELIM, i):
        start = i + len(PRE_DELIM)
        line_end = text.find("\n", start)
        line_end = len(text) if line_end < 0 else line_end
        close = _find_closer(text, PRE_DELIM, start, line_end)

        if close >= 0:
            language, body_start = "", start
        else:
            language, body_start = text[start:line_end], line_end + 1
            close = _find_closer(text, PRE_DELIM, body_start, len(text))

            if close < 0:
                return None

        body_end = close

        if body_end > body_start and text[body_end - 1] == "\n":
            body_end -= 1

        body = _unescape(text[body_start:body_end], CODE_ESCAPABLE)

        return close + len(PRE_DELIM), f'<pre language="{language}">{body}</pre>'

    close = _find_closer(text, CODE_DELIM, i + len(CODE_DELIM), len(text))

    if close < 0:
        return None

    body = _unescape(text[i + len(CODE_DELIM):close], CODE_ESCAPABLE)

    return close + len(CODE_DELIM), f"<code>{body}</code>"


def _backtick_run(text: str, i: int) -> int:
    end = i

    while end < len(text) and text[end] == CODE_DELIM:
        end += 1

    return end - i


def _url_closers(text: str) -> dict:
    """Map the index right after every ``(`` to the index of the ``)`` that ends a url starting there.

    A url ends at the first unescaped ``)`` that is not balanced by a ``(`` inside it, on the same line.
    """
    tokens = []
    depth = 0
    i = 0

    while i < len(text):
        char = text[i]

        if char == ESCAPE_CHAR and i + 1 < len(text) and text[i + 1] in URL_ESCAPABLE:
            i += 2
            continue

        if char == "\n":
            tokens.append((i, char, 0))
            depth = 0
        elif char == "(":
            tokens.append((i, char, depth))
            depth += 1
        elif char == ")":
            tokens.append((i, char, depth))
            depth -= 1

        i += 1

    closers = {}
    # For each depth, the nearest ")" to the right on the current line that is met at that depth
    nearest = {}

    for position, char, depth in reversed(tokens):
        if char == "\n":
            nearest = {}
        elif char == ")":
            nearest[depth] = position
        else:
            close = nearest.get(depth + 1)

            if close is not None:
                closers[position + 1] = close

    return closers


def _url(text: str, k: int, url_closers: dict):
    """Return ``(end, url)`` for the link url starting at *k*, right after its ``(``, or None.

    *end* is the index right after the ``)`` that ends the url. The url may hold balanced parentheses.
    """
    close = url_closers.get(k)

    if close is None or close == k:
        return None

    return close + 1, _unescape(text[k:close], URL_ESCAPABLE)


def _link_closers(text: str, url_closers: dict) -> dict:
    """Map the index of every ``[`` to the index of the ``]`` that balances it.

    Escaped brackets, brackets inside code and the urls of links are skipped, so link text may span lines and hold
    balanced brackets and code spans. One pass keeps parsing linear in the text length.
    """
    closers = {}
    stack = []
    i = 0

    while i < len(text):
        length = _text_escape_length(text, i)

        if length:
            i += length
            continue

        char = text[i]

        if char == CODE_DELIM:
            fixed = _fixed_width(text, i)
            i = fixed[0] if fixed else i + _backtick_run(text, i)
            continue

        if char == "<":
            end = _html_end(text, i)

            if end is not None:
                i = end
                continue

        if char == "[":
            stack.append(i)
        elif char == "]" and stack:
            opener = stack.pop()
            closers[opener] = i

            if i > opener + 1 and text.startswith("(", i + 1):
                url = _url(text, i + 2, url_closers)

                if url:
                    i = url[0]
                    continue

        i += 1

    return closers


def _link(text: str, i: int, closers: dict, url_closers: dict):
    """Return ``(close, end, url)`` for the link whose ``[`` is at *i*, or None.

    *close* is the index of the ``]`` that ends the link text and *end* the index right after the ``)`` that ends
    the url.
    """
    close = closers.get(i)

    if close is None or close == i + 1 or not text.startswith("(", close + 1):
        return None

    url = _url(text, close + 2, url_closers)

    if url is None:
        return None

    return close, url[0], url[1]


def _link_tags(url: str, bang: bool):
    """Return the opening and closing HTML of a link, given its unescaped url."""
    if bang:
        parsed = urllib.parse.urlparse(html.unescape(url))
        params = urllib.parse.parse_qs(parsed.query)

        if parsed.scheme == "tg" and parsed.netloc == "emoji":
            emoji_id = params.get("id", [""])[0]

            if emoji_id.isdigit():
                return f'<tg-emoji emoji-id="{emoji_id}">', "</tg-emoji>"
        elif parsed.scheme == "tg" and parsed.netloc == "time":
            unix_time = params.get("unix", [""])[0]

            if unix_time.isdigit():
                date_time_format = html.escape(params.get("format", [""])[0], quote=True)
                return f'<tg-time unix="{unix_time}" format="{date_time_format}">', "</tg-time>"

    return ("!" if bang else "") + f'<a href="{url}">', "</a>"


def _escape_url(url: str) -> str:
    depth = 0

    for char in url:
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1

            if depth < 0:
                break

    balanced = depth == 0
    out = []

    for index, char in enumerate(url):
        # The ")" that closes the url follows the last character
        following = url[index + 1] if index + 1 < len(url) else ")"

        if char == ESCAPE_CHAR and following in URL_ESCAPABLE:
            out.append(ESCAPE_CHAR + char)
        elif char in "()" and not balanced:
            out.append(ESCAPE_CHAR + char)
        else:
            out.append(char)

    return "".join(out)


def _escape_char(stream: list, index: int, line: str) -> str:
    """Escape one plain character laid out by unparse so that parse reads it back as itself."""
    char, kind = stream[index]
    previous = stream[index - 1][0] if index else ""
    following, following_kind = stream[index + 1] if index + 1 < len(stream) else ("", TEXT)
    line_start = line in ("", BOLD_DELIM)

    if kind == CODE:
        escape = (
            char == CODE_DELIM
            or (char == ESCAPE_CHAR and following in CODE_ESCAPABLE)
            or (char == QUOTE_DELIM and line_start)
        )
    elif char in "`[]":
        escape = True
    elif char in PAIRED_ESCAPABLE:
        # A single one is literal; it only needs escaping when it would pair up with a neighbour
        escape = char in (previous, following)
    elif char == QUOTE_DELIM:
        escape = line_start
    elif char == "!":
        escape = following == "[" and following_kind == TAG
    else:
        escape = False

    return ESCAPE_CHAR + char if escape else char


class Markdown:
    def __init__(self, client: Optional["pyrogram.Client"]):
        self.html = HTML(client)

    @staticmethod
    def _split_quote_marker(line: str):
        for marker, expandable in QUOTE_MARKERS:
            if line.startswith(marker):
                return line[len(marker):], expandable

        return None, False

    @classmethod
    def _quotes_to_html(cls, text: str) -> str:
        lines = text.split("\n")
        out = []
        index = 0
        in_pre = False

        while index < len(lines):
            line = lines[index]
            body, expandable = (None, False) if in_pre else cls._split_quote_marker(line)

            if body is None:
                if _fence_count(line) % 2:
                    in_pre = not in_pre

                out.append(line)
                index += 1
                continue

            # Every line of a quote carries the marker, the fence lines of a pre block inside it included
            start = index
            block = [body]
            unclosed = _fence_count(body) % 2
            # How many lines the quote has up to its last point where every fence is closed
            balanced = 0 if unclosed else 1
            index += 1

            while index < len(lines):
                nxt, nxt_expandable = cls._split_quote_marker(lines[index])

                if nxt is None or nxt_expandable:
                    break

                block.append(nxt)
                unclosed ^= _fence_count(nxt) % 2
                index += 1

                if not unclosed:
                    balanced = len(block)

            if balanced:
                quoted = "\n".join(block[:balanced])

                if expandable and quoted.endswith(SPOILER_DELIM):
                    quoted = quoted[: -len(SPOILER_DELIM)]
                    backslashes = len(quoted) - 1 - len(quoted[:-1].rstrip(ESCAPE_CHAR))

                    # A "\|" escaped against the stripped "||" stays a literal "|" without it
                    if quoted.endswith(ESCAPE_CHAR + "|") and backslashes % 2:
                        quoted = quoted[:-2] + "&#124;"

                tag = "<blockquote expandable>" if expandable else "<blockquote>"
                out.append(f"{tag}{quoted}</blockquote>")

            # A fence opened in the quote but closed outside it: those lines stay as written, markers included
            for line in lines[start + balanced:index]:
                if _fence_count(line) % 2:
                    in_pre = not in_pre

                out.append(line)

        return "\n".join(out)

    @staticmethod
    def _to_html(text: str) -> str:
        out = []
        opened = set()
        # Open links as (index of the "]" that ends the text, index after the url, closing markup)
        links = []
        url_closers = _url_closers(text)
        closers = _link_closers(text, url_closers)
        i = 0

        while i < len(text):
            if links and i >= links[-1][0]:
                _, resume, closing = links.pop()
                out.append(closing)
                i = max(i, resume)
                continue

            limit = links[-1][0] if links else len(text)
            char = text[i]
            length = _text_escape_length(text, i)

            if length:
                out.append(text[i + 1:i + length])
                i += length
                continue

            if char == "<":
                end = _html_end(text, i)

                if end is not None and end <= limit:
                    out.append(text[i:end])
                    i = end
                    continue

            if char == CODE_DELIM:
                fixed = _fixed_width(text, i)

                if fixed and fixed[0] <= limit:
                    out.append(fixed[1])
                    i = fixed[0]
                else:
                    # An unmatched backtick is literal and does not hide the markup after it
                    run = _backtick_run(text, i)
                    out.append(text[i:i + run])
                    i += run

                continue

            bang = char == "!" and text.startswith("[", i + 1)

            if char == "[" or bang:
                link = _link(text, i + bang, closers, url_closers)

                if link and link[1] <= limit:
                    close, end, url = link
                    opening, closing = _link_tags(url, bang)
                    out.append(opening)
                    links.append((close, end, closing))
                    i += 1 + bang
                    continue

            for delim, tag in SIMPLE_DELIMS:
                if text.startswith(delim, i):
                    if delim in opened:
                        opened.remove(delim)
                        out.append(CLOSING_TAG.format(tag))
                    else:
                        opened.add(delim)
                        out.append(OPENING_TAG.format(tag))

                    i += len(delim)
                    break
            else:
                out.append(char)
                i += 1

        return "".join(out)

    async def parse(self, text: str, strict: bool = False):
        if strict:
            text = html.escape(text)

        text = self._quotes_to_html(text)
        text = self._to_html(text)

        return await self.html.parse(text)

    @staticmethod
    def unparse(text: str, entities: list):
        def parse_one(entity, start, end):
            entity_type = entity.type
            kind = None

            if entity_type == MessageEntityType.BOLD:
                start_tag = end_tag = BOLD_DELIM
            elif entity_type == MessageEntityType.ITALIC:
                start_tag = end_tag = ITALIC_DELIM
            elif entity_type == MessageEntityType.UNDERLINE:
                start_tag = end_tag = UNDERLINE_DELIM
            elif entity_type == MessageEntityType.STRIKETHROUGH:
                start_tag = end_tag = STRIKE_DELIM
            elif entity_type == MessageEntityType.CODE:
                start_tag = end_tag = CODE_DELIM
                kind = CODE
            elif entity_type == MessageEntityType.PRE:
                language = getattr(entity, "language", "") or ""
                start_tag = f"{PRE_DELIM}{language}\n"
                end_tag = f"\n{PRE_DELIM}"
                kind = CODE
            elif entity_type == MessageEntityType.BLOCKQUOTE:
                expandable = getattr(entity, "expandable", None)
                start_tag = EXPANDABLE_QUOTE_DELIM if expandable else QUOTE_DELIM
                end_tag = SPOILER_DELIM if expandable else ""
                kind = QUOTE_DELIM

                if expandable:
                    line_end = text.find("\n", end)
                    end = len(text) if line_end < 0 else line_end
            elif entity_type == MessageEntityType.DATE_TIME:
                unix_time = getattr(entity, "unix_time", 0) or 0
                dt_format = getattr(entity, "date_time_format", "") or ""
                start_tag = "!["
                end_tag = (
                    f"](tg://time?unix={unix_time}&format={dt_format})"
                    if dt_format
                    else f"](tg://time?unix={unix_time})"
                )
            elif entity_type == MessageEntityType.CUSTOM_EMOJI:
                start_tag = "!["
                end_tag = f"](tg://emoji?id={entity.custom_emoji_id})"
            elif entity_type == MessageEntityType.SPOILER:
                start_tag = end_tag = SPOILER_DELIM
            elif entity_type == MessageEntityType.TEXT_LINK:
                start_tag = "["
                end_tag = f"]({_escape_url(entity.url)})"
            elif entity_type == MessageEntityType.TEXT_MENTION:
                user = entity.user
                start_tag = "["
                end_tag = f"](tg://user?id={user.id})"
            else:
                return None

            return (start_tag, start), (end_tag, end), kind

        def recursive(span_i: int, hidden: bool) -> int:
            start, end, entity = spans[span_i]
            this = parse_one(entity, start, end)

            if this is None:
                return 1

            (start_tag, start), (end_tag, end), kind = this

            # Markup inside code would read back as code text, so it is left out
            if not hidden:
                marks.append((start, start_tag, kind, True))

            internal_i = span_i + 1

            while internal_i < len(spans) and spans[internal_i][0] < end:
                internal_i += recursive(internal_i, hidden or kind == CODE)

            if not hidden:
                marks.append((end, end_tag, kind, False))

            return internal_i - span_i

        text = utils.add_surrogates(text)

        # On equal spans a quote nests outermost, since its marker starts the line, and code innermost, since it
        # cannot hold other markup
        entities = sorted(
            entities,
            key=lambda e: (
                e.type != MessageEntityType.BLOCKQUOTE,
                e.type in (MessageEntityType.CODE, MessageEntityType.PRE)
            )
        )

        spans = utils.split_crossing_spans(text, entities)

        marks = []

        i = 0

        while i < len(spans):
            i += recursive(i, False)

        marks.sort(key=lambda x: x[0])

        # Lay text and markup out as (character, kind) pairs, starting every quoted line with ">"
        stream = []
        quoted = False
        in_code = 0
        prefix_pending = False

        def emit(chars, kind):
            nonlocal prefix_pending

            for char in chars:
                if prefix_pending:
                    stream.append((QUOTE_DELIM, TAG))
                    prefix_pending = False

                stream.append((char, kind))

                if char == "\n" and quoted:
                    prefix_pending = True

        position = 0

        for offset, tag, kind, opening in marks:
            emit(text[position:offset], CODE if in_code else TEXT)
            position = offset

            if kind == QUOTE_DELIM and not opening:
                quoted = False
                prefix_pending = False

            emit(tag, TAG)

            if kind == QUOTE_DELIM and opening:
                quoted = True
            elif kind == CODE:
                in_code += 1 if opening else -1

        emit(text[position:], CODE if in_code else TEXT)

        out = []
        # What has been written on the current line so far, enough to tell a line start
        line = ""

        for index, (char, kind) in enumerate(stream):
            if kind == TAG:
                piece = char
            elif kind == TEXT and char == ESCAPE_CHAR:
                # Decided below, once what follows it is known
                piece = None
            else:
                piece = _escape_char(stream, index, line)

            out.append(piece)

            if char == "\n":
                line = ""
            elif len(line) <= len(BOLD_DELIM):
                line += char if piece is None else piece

        # A plain backslash is doubled only where parse would otherwise read it as an escape
        following = ""

        for index in range(len(out) - 1, -1, -1):
            piece = out[index]

            if piece is None:
                previous = (out[index - 1] or ESCAPE_CHAR)[-1:] if index else ""
                escapes = _text_escape_length(previous + ESCAPE_CHAR + following, len(previous))
                piece = out[index] = ESCAPE_CHAR * 2 if escapes else ESCAPE_CHAR

            following = (piece + following)[:3]

        return utils.remove_surrogates("".join(out))
