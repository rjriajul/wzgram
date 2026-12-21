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

from typing import Union, Optional

import pyrogram
from pyrogram import raw, utils
from pyrogram.errors import MessageIdInvalid


class UnpinChatMessage:
    async def unpin_chat_message(
        self: "pyrogram.Client",
        chat_id: Union[int, str],
        message_id: int = 0,
        disable_notification: Optional[bool] = None,
        both_sides: Optional[bool] = None,
        business_connection_id: Optional[str] = None,
    ) -> bool:
        """Unpin a message in a group, channel or your own chat.
        You must be an administrator in the chat for this to work and must have the "can_pin_messages" admin
        right in the supergroup or "can_edit_messages" admin right in the channel.

        .. include:: /_includes/usable-by/users-bots.rst

        Parameters:
            chat_id (``int`` | ``str``):
                Unique identifier (int) or username (str) of the target chat.

            message_id (``int``, *optional*):
                Identifier of a message to unpin.
                If not specified, the most recent pinned message (by sending date) will be unpinned.

            business_connection_id (``str``, *optional*):
                Unique identifier of the business connection on behalf of which the
                action is taken.

            disable_notification (``bool``, *optional*):
                Sends the message silently.
                Users will receive a notification with no sound.

            both_sides (``bool``, *optional*):
                Pass True to pin the message for both sides (you and recipient).
                Applicable to private chats only. Defaults to False.

        Returns:
            ``bool``: True on success.

        Example:
            .. code-block:: python

                await app.unpin_chat_message(chat_id, message_id)
        """
        peer = await self.resolve_peer(chat_id)

        if not message_id and not business_connection_id:
            if isinstance(peer, (raw.types.InputPeerChannel, raw.types.InputPeerChannelFromMessage)):
                full = (await self.invoke(raw.functions.channels.GetFullChannel(channel=utils.input_peer_to_input_channel(peer)))).full_chat
            elif isinstance(peer, raw.types.InputPeerChat):
                full = (await self.invoke(raw.functions.messages.GetFullChat(chat_id=peer.chat_id))).full_chat
            else:
                full = (await self.invoke(raw.functions.users.GetFullUser(id=utils.input_peer_to_input_user(peer)))).full_user

            message_id = full.pinned_msg_id

            if not message_id:
                raise MessageIdInvalid

        await self.invoke(
            raw.functions.messages.UpdatePinnedMessage(
                peer=peer,
                id=message_id,
                silent=disable_notification if disable_notification is not None else None,
                unpin=True,
                pm_oneside=not both_sides if both_sides is not None else None
            ),
            business_connection_id=business_connection_id
        )

        return True
