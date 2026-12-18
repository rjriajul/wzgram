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
from pyrogram import raw


class ClickNewsfeedSponsoredMessage:
    async def click_newsfeed_sponsored_message(
        self: "pyrogram.Client",
        message_id: bytes,
        is_media_click: bool = False,
        from_fullscreen: bool = False
    ) -> bool:
        """Tell Telegram that a sponsored message of the newsfeed was clicked.

        .. include:: /_includes/usable-by/users.rst

        Parameters:
            message_id (``bytes``):
                Identifier of the sponsored message, from its *id* field.

            is_media_click (``bool``, *optional*):
                Pass True if the media of the message was clicked.

            from_fullscreen (``bool``, *optional*):
                Pass True if the video was opened in full screen before the click.

        Returns:
            ``bool``: True on success.

        Example:
            .. code-block:: python

                await app.click_newsfeed_sponsored_message(ad.id)
        """
        return await self.invoke(
            raw.functions.messages.ClickSponsoredMessage(
                random_id=message_id,
                media=is_media_click,
                fullscreen=from_fullscreen
            )
        )
