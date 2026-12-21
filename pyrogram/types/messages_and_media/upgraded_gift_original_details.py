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

from datetime import datetime
from typing import Dict, Optional

from pyrogram import raw, types, utils

from ..object import Object


class UpgradedGiftOriginalDetails(Object):
    """Describes the original details about the gift.

    Parameters:
        sender (:obj:`~pyrogram.types.Chat`, *optional*):
            Identifier of the user or the chat that sent the gift.

        receiver (:obj:`~pyrogram.types.Chat`, *optional*):
            Identifier of the user or the chat that received the gift.

        text (:obj:`~pyrogram.types.FormattedText`, *optional*):
            Message added to the gift.

        date (:py:obj:`~datetime.datetime`, *optional*):
            Date when the gift was sent.
    """

    def __init__(
        self,
        *,
        sender: Optional["types.Chat"] = None,
        receiver: Optional["types.Chat"] = None,
        text: Optional["types.FormattedText"] = None,
        date: Optional[datetime] = None
    ):
        super().__init__()

        self.sender = sender
        self.receiver = receiver
        self.text = text
        self.date = date

    @staticmethod
    def _parse_peer(client, peer: "raw.base.Peer", users: dict, chats: dict) -> Optional["types.Chat"]:
        if peer is None:
            return None

        peer_id = utils.get_raw_peer_id(peer)

        if isinstance(peer, raw.types.PeerUser):
            return types.Chat._parse_user_chat(client, users.get(peer_id))

        return types.Chat._parse_chat(client, chats.get(peer_id)) if peer_id in chats else None

    @staticmethod
    async def _parse(
        client,
        attr: "raw.types.StarGiftAttributeOriginalDetails",
        users: Dict[int, "raw.base.User"],
        chats: Dict[int, "raw.base.Chat"]
    ) -> "UpgradedGiftOriginalDetails":
        sender_id = utils.get_raw_peer_id(attr.sender_id)
        recipient_id = utils.get_raw_peer_id(attr.recipient_id)

        return UpgradedGiftOriginalDetails(
            sender=UpgradedGiftOriginalDetails._parse_peer(client, attr.sender_id, users, chats),
            receiver=UpgradedGiftOriginalDetails._parse_peer(client, attr.recipient_id, users, chats),
            text=types.FormattedText._parse(client, attr.message),
            date=utils.timestamp_to_datetime(attr.date),
        )

