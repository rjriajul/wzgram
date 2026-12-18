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

from typing import AsyncGenerator, Optional

import pyrogram
from pyrogram import raw, types, utils


class GetNewsfeed:
    async def get_newsfeed(
        self: "pyrogram.Client",
        chat_folder_id: int = 0,
        from_position: Optional["types.NewsfeedPosition"] = None,
        from_read_position: bool = False,
        offset: int = 0,
        limit: int = 0
    ) -> AsyncGenerator["types.Message", None]:
        """Get the channel posts of the newsfeed, newest first.

        The feed also has the joined channels that are hidden from the chat list.
        Telegram decides who can use the newsfeed and may ask for Telegram Premium.

        .. include:: /_includes/usable-by/users.rst

        Parameters:
            chat_folder_id (``int``, *optional*):
                Identifier of a chat folder, to get only the posts of its channels.
                Defaults to 0 (all joined channels).

            from_position (:obj:`~pyrogram.types.NewsfeedPosition`, *optional*):
                Position to start from.
                Defaults to the newest post.

            from_read_position (``bool``, *optional*):
                Pass True to start from the last read post. *from_position* is ignored then.

            offset (``int``, *optional*):
                Number of posts to skip from the starting position.
                Pass a value from -99 to -1 to also get newer posts.

            limit (``int``, *optional*):
                Limits the number of posts to be retrieved.
                By default, no limit is applied and all posts are returned.

        Returns:
            ``Generator``: A generator yielding :obj:`~pyrogram.types.Message` objects.

        Example:
            .. code-block:: python

                async for message in app.get_newsfeed(limit=100):
                    print(message.text)
        """
        current = 0
        total = limit or (1 << 31) - 1
        limit = min(100, max(total, -offset))
        position = None
        last = None

        if from_position is not None and not from_read_position:
            position = await from_position.write(self)

        while True:
            r = await self.invoke(
                raw.functions.feed.GetFeed(
                    filter_id=chat_folder_id,
                    offset_position=position,
                    offset_to_max_read=from_read_position,
                    add_offset=offset,
                    limit=limit,
                    hash=0
                )
            )

            if not getattr(r, "messages", None):
                return

            users = {i.id: i for i in r.users}
            chats = {i.id: i for i in r.chats}
            fresh = False

            for post in r.messages:
                if isinstance(post, raw.types.MessageEmpty):
                    continue

                key = (utils.get_raw_peer_id(post.peer_id), post.id)
                position = raw.types.FeedPosition(date=post.date, peer=post.peer_id, id=post.id)

                if key == last:
                    continue

                last = key
                fresh = True

                yield await types.Message._parse(self, post, users, chats, replies=0)

                current += 1

                if current >= total:
                    return

            if not fresh:
                return

            from_read_position = False
            offset = 0
            limit = min(100, total - current + 1)
