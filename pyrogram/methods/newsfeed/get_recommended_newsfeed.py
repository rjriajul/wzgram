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


class GetRecommendedNewsfeed:
    async def get_recommended_newsfeed(
        self: "pyrogram.Client",
        limit: int = 100,
        refresh: bool = False
    ) -> "types.NewsfeedRecommendations":
        """Get the channel posts Telegram recommends in the newsfeed.

        Telegram decides who can use the newsfeed and may ask for Telegram Premium.

        .. include:: /_includes/usable-by/users.rst

        Parameters:
            limit (``int``, *optional*):
                Maximum number of posts to get, 1-200.
                Defaults to 100.

            refresh (``bool``, *optional*):
                Pass True when the user asked for fresh recommendations.

        Returns:
            :obj:`~pyrogram.types.NewsfeedRecommendations`: The recommended posts.

        Example:
            .. code-block:: python

                feed = await app.get_recommended_newsfeed(limit=20)

                for item in feed.items:
                    print(item)
        """
        r = await self.invoke(raw.functions.feed.GetForYou(limit=limit, refresh=refresh))

        return await types.NewsfeedRecommendations._parse(self, r)
