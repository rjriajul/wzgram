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

from typing import List, Union

import pyrogram
from pyrogram import raw, utils


class ReorderActiveUsernames:
    async def reorder_active_usernames(
        self: "pyrogram.Client",
        chat_id: Union[int, str],
        usernames: List[str]
    ) -> bool:
        """Change the order of the active usernames of a chat.

        Works for your own account, for bots you own and for channels and supergroups you administer.

        .. include:: /_includes/usable-by/users.rst

        Parameters:
            chat_id (``int`` | ``str``):
                Unique identifier (int) or username (str) of the target chat.
                For your own account you can simply use "me" or "self".

            usernames (List of ``str``):
                The new order of active usernames.
                All currently active usernames must be specified.

        Returns:
            ``bool``: True on success.

        Raises:
            ValueError: In case the chat id belongs to a basic group.

        Example:
            .. code-block:: python

                # Reorder the active usernames of your own account
                await app.reorder_active_usernames("me", ["wzgram", "wzgrambot"])
        """
        peer = await self.resolve_peer(chat_id)

        if isinstance(peer, raw.types.InputPeerSelf) or (
            isinstance(peer, (raw.types.InputPeerUser, raw.types.InputPeerUserFromMessage))
            and self.me is not None
            and peer.user_id == self.me.id
        ):
            return bool(
                await self.invoke(
                    raw.functions.account.ReorderUsernames(order=usernames)
                )
            )
        elif isinstance(peer, (raw.types.InputPeerUser, raw.types.InputPeerUserFromMessage)):
            return bool(
                await self.invoke(
                    raw.functions.bots.ReorderUsernames(bot=utils.input_peer_to_input_user(peer), order=usernames)
                )
            )
        elif isinstance(peer, (raw.types.InputPeerChannel, raw.types.InputPeerChannelFromMessage)):
            return bool(
                await self.invoke(
                    raw.functions.channels.ReorderUsernames(channel=utils.input_peer_to_input_channel(peer), order=usernames)
                )
            )
        else:
            raise ValueError(f'The chat_id "{chat_id}" belongs to a basic group')
