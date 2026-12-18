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

from typing import Union

import pyrogram
from pyrogram import raw


class SetNewsfeedMessageInterest:
    async def set_newsfeed_message_interest(
        self: "pyrogram.Client",
        chat_id: Union[int, str],
        message_id: int,
        is_interesting: bool
    ) -> bool:
        """Tell Telegram whether the user likes a recommended post, to improve later recommendations.

        .. include:: /_includes/usable-by/users.rst

        Parameters:
            chat_id (``int`` | ``str``):
                Unique identifier (int) or username (str) of the channel.

            message_id (``int``):
                Identifier of the recommended post.

            is_interesting (``bool``):
                Pass True if the user likes the post, False otherwise.

        Returns:
            ``bool``: True on success.

        Example:
            .. code-block:: python

                await app.set_newsfeed_message_interest(chat_id, message_id, False)
        """
        rpc = raw.functions.feed.LikePost if is_interesting else raw.functions.feed.DislikePost

        return await self.invoke(
            rpc(peer=await self.resolve_peer(chat_id), msg_id=message_id)
        )
