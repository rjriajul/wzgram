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

# ***************************
# GENERATED FILE - DO NOT EDIT
# Source: tl:channels.restrictSponsoredMessages
# ***************************

from typing import Union, Optional

import pyrogram
from pyrogram import utils
from pyrogram import raw
from pyrogram import types


class RestrictSponsoredMessages:
    async def restrict_sponsored_messages(
        self: "pyrogram.Client",
        chat_id: Union[int, str],
        restricted: Optional[bool] = None,
    ) -> "types.Message":
        """Restrict sponsored messages in a channel.

        .. include:: /_includes/usable-by/users.rst

        Parameters:

            restricted (bool, *optional*): Whether sponsored messages are restricted

            chat_id (``int`` | ``str``):
                Unique identifier (int) or username (str) of the target chat.



        Returns:
            :obj:`~pyrogram.types.Message`

        Example:
            .. code-block:: python

                await app.restrict_sponsored_messages(chat_id, ...)
        """

        r = await self.invoke(
            raw.functions.channels.RestrictSponsoredMessages(
                
                channel=utils.input_peer_to_input_channel(await self.resolve_peer(chat_id)),
                restricted=restricted,
            )
        )

        for i in r.updates:
            if isinstance(i, (raw.types.UpdateNewMessage,
                              raw.types.UpdateNewChannelMessage,
                              raw.types.UpdateNewScheduledMessage)):
                return await types.Message._parse(
                    self, i.message,
                    {i.id: i for i in r.users},
                    {i.id: i for i in r.chats},
                    is_scheduled=isinstance(i, raw.types.UpdateNewScheduledMessage)
                )
