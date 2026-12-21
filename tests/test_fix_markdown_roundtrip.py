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

import pytest

from pyrogram import enums, types
from pyrogram.parser.markdown import Markdown
from pyrogram.parser.parser import Parser

T = enums.MessageEntityType


def entity(entity_type, offset, length, **extra):
    return types.MessageEntity(type=entity_type, offset=offset, length=length, **extra)


def shape_sent(entities):
    shaped = []

    for e in entities:
        extra = e.url or e.language or None

        if e.type == T.BLOCKQUOTE:
            extra = bool(e.expandable)
        elif e.type == T.CUSTOM_EMOJI:
            extra = e.custom_emoji_id

        shaped.append((e.type.name, e.offset, e.length, extra))

    return sorted(shaped)


def shape_parsed(entities):
    shaped = []

    for e in entities or []:
        entity_type = T(type(e))
        extra = getattr(e, "url", None) or getattr(e, "language", None) or None

        if entity_type == T.BLOCKQUOTE:
            extra = bool(e.collapsed)
        elif entity_type == T.CUSTOM_EMOJI:
            extra = e.document_id

        shaped.append((entity_type.name, e.offset, e.length, extra))

    return sorted(shaped)


ROUND_TRIPS = {
    "bold markup as plain text": ("**not bold**", []),
    "underscores as plain text": ("snake_case_x and __y__", []),
    "backticks as plain text": ("a `b` and ```c```", []),
    "backslashes as plain text": ("a \\*\\*b\\*\\* C:\\Users\\ end\\", []),
    "brackets and bang as plain text": ("![a](b) [c] (d)", []),
    "shrug, LaTeX and paths as plain text": ("¯\\_(ツ)_/¯ \\(x\\) C:\\Users\\ a\\*b ]\\(c", []),
    "backslashes next to delimiter characters": ("_\\_ *\\\\* \\\\-- |\\|", []),
    "quote markers as plain text": ("> q\n**> r||\n>", []),
    "every delimiter as plain text": ("~~ -- || ** __ ``` ~ - | * _", []),
    "underline next to an escaped dash": ("a\\-", [entity(T.UNDERLINE, 0, 3)]),
    "underline between dashes": ("-a-", [entity(T.UNDERLINE, 1, 1)]),
    "underline over dashes": ("-a-", [entity(T.UNDERLINE, 0, 3)]),
    "bold next to stars": ("*a*b*", [entity(T.BOLD, 1, 3)]),
    "spoiler next to a pipe": ("|x|", [entity(T.SPOILER, 1, 1)]),
    "adjacent styles of the same kind": ("ab", [entity(T.ITALIC, 0, 1), entity(T.ITALIC, 1, 1)]),
    "url with balanced parentheses": ("wiki", [entity(T.TEXT_LINK, 0, 4, url="https://e.org/a_(b)")]),
    "url with an unbalanced parenthesis": ("wiki", [entity(T.TEXT_LINK, 0, 4, url="https://e.org/a)\\")]),
    "link text spanning lines": ("a\nb", [entity(T.TEXT_LINK, 0, 3, url="https://e.org/")]),
    "link text holding brackets": ("x [y] z", [entity(T.TEXT_LINK, 0, 7, url="https://e.org/")]),
    "bold inside a link": ("go now", [entity(T.TEXT_LINK, 0, 6, url="https://e.org/"), entity(T.BOLD, 3, 3)]),
    "code inside a link, link first": (
        "list[int]",
        [entity(T.TEXT_LINK, 0, 9, url="https://e.org/"), entity(T.CODE, 0, 9)],
    ),
    "code inside a link, code first": (
        "list[int]",
        [entity(T.CODE, 0, 9), entity(T.TEXT_LINK, 0, 9, url="https://e.org/")],
    ),
    "code holding a backtick and backslashes": ("a`b\\` c\\", [entity(T.CODE, 0, 8)]),
    "code holding markup characters": ("**[x](y)** > z", [entity(T.CODE, 0, 14)]),
    "pre holding fences and a quote marker": (
        "```\n>q\nx = `y`\n\\",
        [entity(T.PRE, 0, 16, language="py")],
    ),
    "fence inside a quote, quote first": (
        "a\nb\nc",
        [entity(T.BLOCKQUOTE, 0, 3), entity(T.PRE, 0, 3)],
    ),
    "fence inside a quote, pre first": (
        "a\nb\nc",
        [entity(T.PRE, 0, 3), entity(T.BLOCKQUOTE, 0, 3)],
    ),
    "fence inside an expandable quote": (
        "a\nb\nc",
        [entity(T.BLOCKQUOTE, 0, 3, expandable=True), entity(T.PRE, 2, 1, language="py")],
    ),
    "quote starting with a quote marker": ("> a\n> b", [entity(T.BLOCKQUOTE, 0, 7)]),
    "quote and bold on the same span": ("x\ny", [entity(T.BOLD, 0, 3), entity(T.BLOCKQUOTE, 0, 3, expandable=True)]),
    "bold quote marker at a line start": ("x\n>y", [entity(T.BOLD, 2, 2)]),
    "expandable quote ending with a pipe": ("a|", [entity(T.BLOCKQUOTE, 0, 2, expandable=True)]),
    "spoiler ending an expandable quote": (
        "a b",
        [entity(T.BLOCKQUOTE, 0, 3, expandable=True), entity(T.SPOILER, 2, 1)],
    ),
    "bold inside an expandable quote": (
        "q x",
        [entity(T.BLOCKQUOTE, 0, 3, expandable=True), entity(T.BOLD, 2, 1)],
    ),
    "bang before a link": ("!a", [entity(T.TEXT_LINK, 1, 1, url="https://e.org/")]),
    "bang before an emoji-like link": ("!a", [entity(T.TEXT_LINK, 1, 1, url="tg://emoji?id=5")]),
    "custom emoji": ("👍 ok", [entity(T.CUSTOM_EMOJI, 0, 2, custom_emoji_id=5)]),
    "nested bold and italic": ("hello", [entity(T.BOLD, 0, 5), entity(T.ITALIC, 1, 3)]),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("strict", [False, True], ids=["default", "strict"])
@pytest.mark.parametrize("text,entities", list(ROUND_TRIPS.values()), ids=list(ROUND_TRIPS))
async def test_markdown_round_trip(text, entities, strict):
    unparsed = Parser.unparse(text, entities, is_html=False)
    parsed = await Markdown(None).parse(unparsed, strict)

    assert parsed["message"] == text, unparsed
    assert shape_parsed(parsed["entities"]) == shape_sent(entities), unparsed


@pytest.mark.asyncio
@pytest.mark.parametrize("strict", [False, True], ids=["default", "strict"])
async def test_lone_backtick_is_literal_and_later_markup_parses(strict):
    parsed = await Markdown(None).parse("don`t **bold**", strict)

    assert parsed["message"] == "don`t bold"
    assert shape_parsed(parsed["entities"]) == [("BOLD", 6, 4, None)]


@pytest.mark.asyncio
async def test_lone_backtick_round_trips():
    entities = [entity(T.BOLD, 6, 4)]
    unparsed = Parser.unparse("don`t bold", entities, is_html=False)
    parsed = await Markdown(None).parse(unparsed, True)

    assert parsed["message"] == "don`t bold"
    assert shape_parsed(parsed["entities"]) == shape_sent(entities)


@pytest.mark.asyncio
@pytest.mark.parametrize("strict", [False, True], ids=["default", "strict"])
@pytest.mark.parametrize("source,message", [
    ("\\*\\*b\\*\\*", "**b**"),
    ("a \\_\\_b\\_\\_ \\`c\\` \\[d\\](e) \\\\", "a __b__ `c` [d](e) \\"),
    ("C:\\Users\\n", "C:\\Users\\n"),
    ("\\>quote", ">quote"),
    ("`a \\* b`", "a \\* b"),
    ("¯\\_(ツ)_/¯", "¯\\_(ツ)_/¯"),
    ("\\(x\\) and \\*y\\*", "\\(x\\) and \\*y\\*"),
    ("a \\-- b \\~~c", "a -- b ~~c"),
    ("[a]\\(b)", "[a](b)"),
])
async def test_backslash_escapes(source, message, strict):
    parsed = await Markdown(None).parse(source, strict)
    codes = 1 if source.startswith("`") else 0

    assert parsed["message"] == message
    assert len(parsed["entities"] or []) == codes


@pytest.mark.asyncio
async def test_url_with_nested_parentheses_parses_whole():
    parsed = await Markdown(None).parse("[wiki](https://e.org/a_(b)) after", True)

    assert parsed["message"] == "wiki after"
    assert shape_parsed(parsed["entities"]) == [("TEXT_LINK", 0, 4, "https://e.org/a_(b)")]


@pytest.mark.asyncio
async def test_link_text_may_span_lines():
    parsed = await Markdown(None).parse("[a\nb](https://e.org/)", True)

    assert parsed["message"] == "a\nb"
    assert shape_parsed(parsed["entities"]) == [("TEXT_LINK", 0, 3, "https://e.org/")]


@pytest.mark.asyncio
@pytest.mark.parametrize("strict", [False, True], ids=["default", "strict"])
@pytest.mark.parametrize("source,message,expected", [
    (
        ">```py\nprint(1)\n```\n>real quote",
        ">print(1)\nreal quote",
        [("BLOCKQUOTE", 10, 10, False), ("PRE", 1, 8, "py")],
    ),
    (">```\ncode\n```", ">code", [("PRE", 1, 4, None)]),
    (
        "> see ```\ncode\n```\n> quote",
        "> see code\n quote",
        [("BLOCKQUOTE", 11, 6, False), ("PRE", 6, 4, None)],
    ),
    (
        ">a\n>```py\nx\n```",
        "a\n>x",
        [("BLOCKQUOTE", 0, 1, False), ("PRE", 3, 1, "py")],
    ),
])
async def test_fence_opened_in_a_quote_and_closed_outside_it(source, message, expected, strict):
    parsed = await Markdown(None).parse(source, strict)

    assert parsed["message"] == message
    assert shape_parsed(parsed["entities"]) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("source,message,expected", [
    (
        '<code>re.compile(r"\\(\\d+\\)\\[x\\]")</code>',
        're.compile(r"\\(\\d+\\)\\[x\\]")',
        [("CODE", 0, 27, None)],
    ),
    (
        '<pre>grep -E "^\\-\\-foo\\*" file</pre>',
        'grep -E "^\\-\\-foo\\*" file',
        [("PRE", 0, 25, None)],
    ),
    (
        '<pre language="python">s = "C:\\\\Users"</pre>',
        's = "C:\\\\Users"',
        [("PRE", 0, 15, "python")],
    ),
    (
        '<a href="https://x.com/a\\_b__c">t</a> <b>\\*\\*x</b>',
        "t **x",
        [("BOLD", 2, 3, None), ("TEXT_LINK", 0, 1, "https://x.com/a\\_b__c")],
    ),
])
async def test_default_mode_keeps_html_code_and_attributes_as_written(source, message, expected):
    parsed = await Markdown(None).parse(source)

    assert parsed["message"] == message
    assert shape_parsed(parsed["entities"]) == expected


@pytest.mark.asyncio
async def test_prefixed_fence_lines_stay_in_the_quote():
    parsed = await Markdown(None).parse(">```\n>a\n>b\n>```\nc", True)

    assert parsed["message"] == "a\nb\nc"
    assert shape_parsed(parsed["entities"]) == [("BLOCKQUOTE", 0, 3, False), ("PRE", 0, 3, None)]
