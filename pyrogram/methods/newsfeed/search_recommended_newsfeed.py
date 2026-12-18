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

import pyrogram
from pyrogram import raw, types


class SearchRecommendedNewsfeed:
    async def search_recommended_newsfeed(
        self: "pyrogram.Client",
        query: str,
        limit: int = 100
    ) -> "types.NewsfeedRecommendations":
        """Search the channel posts Telegram recommends in the newsfeed.

        Telegram decides who can use the newsfeed and may ask for Telegram Premium.

        .. include:: /_includes/usable-by/users.rst

        Parameters:
            query (``str``):
                Text to search for. Must not be empty.

            limit (``int``, *optional*):
                Maximum number of posts to get, 1-200.
                Defaults to 100.

        Returns:
            :obj:`~pyrogram.types.NewsfeedRecommendations`: The posts that match.

        Example:
            .. code-block:: python

                feed = await app.search_recommended_newsfeed("python")
        """
        r = await self.invoke(raw.functions.feed.GetForYou(query=query, limit=limit))

        return await types.NewsfeedRecommendations._parse(self, r)
