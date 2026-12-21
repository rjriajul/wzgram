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

from typing import Optional, Union

import pyrogram
from pyrogram import utils
from pyrogram import raw, types


class SetEmojiStatus:
    async def set_emoji_status(
        self: "pyrogram.Client",
        emoji_status: Optional["types.EmojiStatus"] = None,
        chat_id: Optional[Union[int, str]] = None
    ) -> bool:
        """Set the emoji status.

        .. include:: /_includes/usable-by/users.rst

        Parameters:
            emoji_status (:obj:`~pyrogram.types.EmojiStatus`, *optional*):
                The emoji status to set. None to remove.

            chat_id (``int`` | ``str``, *optional*):
                Unique identifier (int) or username (str) of a channel to set the status of,
                rather than your own account.

        Returns:
            ``bool``: On success, True is returned.

        Example:
            .. code-block:: python

                from wzgram import types

                await app.set_emoji_status(types.EmojiStatus(custom_emoji_id=1234567890987654321))
        """
        status = (
            emoji_status.write()
            if emoji_status
            else raw.types.EmojiStatusEmpty()
        )

        await self.invoke(
            raw.functions.channels.UpdateEmojiStatus(
                channel=utils.input_peer_to_input_channel(await self.resolve_peer(chat_id)),
                emoji_status=status
            )
            if chat_id is not None else
            raw.functions.account.UpdateEmojiStatus(
                emoji_status=status
            )
        )

        return True
