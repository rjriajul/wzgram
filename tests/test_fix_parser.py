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
from pyrogram.parser.html import HTML
from pyrogram.parser.markdown import Markdown


@pytest.mark.asyncio
async def test_html_unparse_escapes_href_quotes():
    url = 'https://x.com/"q"&a=<b>'
    entity = types.MessageEntity(type=enums.MessageEntityType.TEXT_LINK, offset=0, length=4, url=url)
    unparsed = HTML.unparse("link", [entity])
    parsed = await HTML(None).parse(unparsed)
    assert parsed["message"] == "link"
    assert parsed["entities"][0].url == url


@pytest.mark.asyncio
async def test_strict_markdown_keeps_date_time_format():
    parsed = await Markdown(None).parse("![t](tg://time?unix=5&format=r)", strict=True)
    entity = parsed["entities"][0]
    assert entity.date == 5
    assert entity.relative is True
