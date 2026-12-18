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


class GetNewsfeedSponsoredMessages:
    async def get_newsfeed_sponsored_messages(
        self: "pyrogram.Client",
        for_recommendations: bool = False
    ) -> "types.NewsfeedSponsoredMessages":
        """Get the sponsored messages of the newsfeed and where to show them.

        .. include:: /_includes/usable-by/users.rst

        Parameters:
            for_recommendations (``bool``, *optional*):
                Pass True for the recommended posts, False for the regular channel feed.

        Returns:
            :obj:`~pyrogram.types.NewsfeedSponsoredMessages`: The sponsored messages and their placement.

        Example:
            .. code-block:: python

                ads = await app.get_newsfeed_sponsored_messages()
        """
        r = await self.invoke(raw.functions.feed.GetSponsoredMessages(for_you=for_recommendations))

        return types.NewsfeedSponsoredMessages._parse(self, r)
