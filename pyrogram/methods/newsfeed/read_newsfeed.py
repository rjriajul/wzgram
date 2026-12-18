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


class ReadNewsfeed:
    async def read_newsfeed(
        self: "pyrogram.Client",
        position: "types.NewsfeedPosition",
        chat_folder_id: int = 0
    ) -> bool:
        """Mark the posts of the newsfeed as read up to a position.

        .. include:: /_includes/usable-by/users.rst

        Parameters:
            position (:obj:`~pyrogram.types.NewsfeedPosition`):
                Position of the last read post.

            chat_folder_id (``int``, *optional*):
                Identifier of the chat folder the feed was opened for.
                Defaults to 0 (all joined channels).

        Returns:
            ``bool``: True on success.

        Example:
            .. code-block:: python

                async for message in app.get_newsfeed(limit=1):
                    await app.read_newsfeed(
                        types.NewsfeedPosition(date=message.date, chat_id=message.chat.id, message_id=message.id)
                    )
        """
        await self.invoke(
            raw.functions.feed.ReadFeed(
                filter_id=chat_folder_id,
                max_position=await position.write(self)
            )
        )

        return True
