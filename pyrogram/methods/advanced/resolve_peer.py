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

import logging
import re
from typing import Optional, Union

import pyrogram
from pyrogram import enums, raw
from pyrogram import utils
from pyrogram.errors import BadRequest, PeerIdInvalid

log = logging.getLogger(__name__)

# Chats whose messages name their sender with a from_id that can be resolved
# through the message itself.
_FROM_MESSAGE_CHAT_TYPES = (
    enums.ChatType.GROUP,
    enums.ChatType.SUPERGROUP,
    enums.ChatType.FORUM,
)


class ResolvePeer:
    async def _resolve_peer_from_message_cache(
        self: "pyrogram.Client",
        peer_id: int
    ) -> Optional[Union[raw.types.InputPeerUserFromMessage, raw.types.InputPeerChannelFromMessage]]:
        """Build an InputPeer for a user or channel without a known access hash
        from a cached group message it sent, newest message first."""
        # Snapshot: the awaits below may let new messages into the cache.
        for key, message in reversed(list(self.message_cache.store.items())):
            if len(key) != 2 or message is None or message.chat is None:
                continue

            if message.chat.type not in _FROM_MESSAGE_CHAT_TYPES:
                continue

            from_id = getattr(message.raw, "from_id", None)

            if not isinstance(from_id, (raw.types.PeerUser, raw.types.PeerChannel)):
                continue

            if utils.get_peer_id(from_id) != peer_id:
                continue

            try:
                chat_peer = await self.storage.get_peer_by_id(message.chat.id)
            except KeyError:
                continue

            if isinstance(from_id, raw.types.PeerUser):
                return raw.types.InputPeerUserFromMessage(
                    peer=chat_peer,
                    msg_id=message.id,
                    user_id=from_id.user_id
                )

            return raw.types.InputPeerChannelFromMessage(
                peer=chat_peer,
                msg_id=message.id,
                channel_id=from_id.channel_id
            )

        return None

    async def resolve_peer(
        self: "pyrogram.Client",
        peer_id: Union[int, str]
    ) -> Union["raw.base.InputPeer", "raw.base.InputUser", "raw.base.InputChannel"]:
        """Get the InputPeer of a known peer id.
        Useful whenever an InputPeer type is required.

        .. note::

            This is a utility method intended to be used **only** when working with raw
            :obj:`functions <pyrogram.raw.functions>` (i.e: a Telegram API method you wish to use which is not
            available yet in the Client class as an easy-to-use method).

        .. include:: /_includes/usable-by/users-bots.rst

        Parameters:
            peer_id (``int`` | ``str``):
                The peer id you want to extract the InputPeer from.
                Can be a direct id (int), a username (str), a phone number (str) or a t.me link (str).

        Returns:
            ``InputPeer``: On success, the resolved peer id is returned in form of an InputPeer object.

        Raises:
            KeyError: In case the peer doesn't exist in the internal database.
        """
        if not self.is_connected:
            raise ConnectionError("Client has not been started yet")

        if isinstance(peer_id, str):
            match = self.CHANNEL_MESSAGE_LINK_RE.match(peer_id.lower())

            if match:
                peer_id = match.group(1)

                if peer_id.isdigit():
                    peer_id = utils.get_channel_id(int(peer_id))

        try:
            return await self.storage.get_peer_by_id(peer_id)
        except KeyError:
            if isinstance(peer_id, str):
                if peer_id in ("self", "me"):
                    return raw.types.InputPeerSelf()

                peer_id = re.sub(r"[@+\s]", "", peer_id.lower())

                try:
                    int(peer_id)
                except ValueError:
                    try:
                        return await self.storage.get_peer_by_username(peer_id)
                    except KeyError:
                        await self.invoke(
                            raw.functions.contacts.ResolveUsername(
                                username=peer_id
                            )
                        )

                        return await self.storage.get_peer_by_username(peer_id)
                else:
                    try:
                        return await self.storage.get_peer_by_phone_number(peer_id)
                    except KeyError:
                        if not peer_id.isdigit():
                            raise PeerIdInvalid

                        try:
                            r = await self.invoke(raw.functions.contacts.ResolvePhone(phone=peer_id))
                        except BadRequest as e:
                            raise PeerIdInvalid from e

                        return await self.storage.get_peer_by_id(utils.get_peer_id(r.peer))

            peer_type = utils.get_peer_type(peer_id)

            if peer_type == "secret_chat":
                raise PeerIdInvalid

            try:
                if peer_type == "user":
                    await self.fetch_peers(
                        await self.invoke(
                            raw.functions.users.GetUsers(
                                id=[
                                    raw.types.InputUser(
                                        user_id=peer_id,
                                        access_hash=0
                                    )
                                ]
                            )
                        )
                    )
                elif peer_type == "chat":
                    await self.invoke(
                        raw.functions.messages.GetChats(
                            id=[-peer_id]
                        )
                    )
                else:
                    await self.invoke(
                        raw.functions.channels.GetChannels(
                            id=[
                                raw.types.InputChannel(
                                    channel_id=utils.get_channel_id(peer_id),
                                    access_hash=0
                                )
                            ]
                        )
                    )
            except BadRequest:
                if peer_type in ("user", "channel"):
                    from_message = await self._resolve_peer_from_message_cache(peer_id)

                    if from_message is not None:
                        return from_message

                raise

            try:
                return await self.storage.get_peer_by_id(peer_id)
            except KeyError:
                if peer_type in ("user", "channel"):
                    from_message = await self._resolve_peer_from_message_cache(peer_id)

                    if from_message is not None:
                        return from_message

                raise PeerIdInvalid
