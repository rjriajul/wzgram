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

import json
from typing import Union, Optional

import pyrogram
from pyrogram import raw, enums


class SendChatAction:
    async def send_chat_action(
        self: "pyrogram.Client",
        chat_id: Union[int, str],
        action: "enums.ChatAction",
        top_msg_id: Optional[int] = None,
        business_connection_id: Optional[str] = None,
        progress: int = 0,
        emoji: Optional[str] = None,
        message_id: Optional[int] = None,
        interaction: Optional[Union[dict, str]] = None
    ) -> bool:
        """Tell the other party that something is happening on your side.

        .. include:: /_includes/usable-by/users-bots.rst

        Parameters:
            chat_id (``int`` | ``str``):
                Unique identifier (int) or username (str) of the target chat.
                For your personal cloud (Saved Messages) you can simply use "me" or "self".
                For a contact that exists in your Telegram address book you can use his phone number (str).

            action (:obj:`~pyrogram.enums.ChatAction`):
                Type of action to broadcast.

            top_msg_id (``int``, *optional*):
                Unique identifier of the forum topic the action is broadcast to.

            business_connection_id (``str``, *optional*):
                Unique identifier of the business connection on behalf of which the action will be sent.

            progress (``int``, *optional*):
                Progress of the upload or import, from 0 to 100. Used only by the upload and history import actions.

            emoji (``str``, *optional*):
                Emoji of the animation. Required by :obj:`~pyrogram.enums.ChatAction.EMOJI_INTERACTION` and
                :obj:`~pyrogram.enums.ChatAction.EMOJI_INTERACTION_SEEN`.

            message_id (``int``, *optional*):
                Identifier of the message the emoji interaction refers to. Required by
                :obj:`~pyrogram.enums.ChatAction.EMOJI_INTERACTION`.

            interaction (``dict`` | ``str``, *optional*):
                Interaction data of the emoji animation. A dict is serialized to JSON; a str is sent as is.
                Required by :obj:`~pyrogram.enums.ChatAction.EMOJI_INTERACTION`.

        Returns:
            ``bool``: On success, True is returned.

        Raises:
            ValueError: In case the provided string is not a valid chat action, a required argument of the
                action is missing or progress is out of range.

        Example:
            .. code-block:: python

                from wzgram import enums

                # Send "typing" chat action
                await app.send_chat_action(chat_id, enums.ChatAction.TYPING)

                # Send "upload_video" chat action
                await app.send_chat_action(chat_id, enums.ChatAction.UPLOAD_VIDEO)

                # Send "playing" chat action
                await app.send_chat_action(chat_id, enums.ChatAction.PLAYING)

                # Cancel any current chat action
                await app.send_chat_action(chat_id, enums.ChatAction.CANCEL)

                # Send "emoji interaction" animation
                await app.send_chat_action(
                    chat_id,
                    enums.ChatAction.EMOJI_INTERACTION,
                    emoji="👍",
                    message_id=message_id,
                    interaction={"v": 1}
                )

                # Mark "emoji interaction" animation as seen
                await app.send_chat_action(chat_id, enums.ChatAction.EMOJI_INTERACTION_SEEN, emoji="👍")
        """

        if action == enums.ChatAction.EMOJI_INTERACTION:
            if emoji is None or message_id is None or interaction is None:
                raise ValueError("EMOJI_INTERACTION requires emoji, message_id and interaction")

            raw_action = raw.types.SendMessageEmojiInteraction(
                emoticon=emoji,
                msg_id=message_id,
                interaction=raw.types.DataJSON(
                    data=interaction if isinstance(interaction, str) else json.dumps(interaction)
                )
            )
        elif action == enums.ChatAction.EMOJI_INTERACTION_SEEN:
            if emoji is None:
                raise ValueError("EMOJI_INTERACTION_SEEN requires emoji")

            raw_action = raw.types.SendMessageEmojiInteractionSeen(emoticon=emoji)
        elif "upload" in action.name.lower() or "history" in action.name.lower():
            if not 0 <= progress <= 100:
                raise ValueError("progress must be between 0 and 100")

            raw_action = action.value(progress=progress)
        else:
            raw_action = action.value()

        return await self.invoke(
            raw.functions.messages.SetTyping(
                peer=await self.resolve_peer(chat_id),
                action=raw_action,
                top_msg_id=top_msg_id
            ),
            business_connection_id=business_connection_id
        )
