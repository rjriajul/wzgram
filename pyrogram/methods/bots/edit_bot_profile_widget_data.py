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

from typing import Optional

import pyrogram
from pyrogram import raw


class EditBotProfileWidgetData:
    async def edit_bot_profile_widget_data(
        self: "pyrogram.Client",
        public_data: str,
        cache_time: Optional[int] = None
    ) -> bool:
        """Edit the public data of the widget shown in the bot's profile.

        .. include:: /_includes/usable-by/bots.rst

        Parameters:
            public_data (``str``):
                New public data of the widget.

            cache_time (``int``, *optional*):
                Time in seconds the data may be cached, 5-3600.
                Leave it out to keep the current value.

        Returns:
            ``bool``: True on success.

        Example:
            .. code-block:: python

                await app.edit_bot_profile_widget_data('{"score": 10}', cache_time=60)
        """
        return await self.invoke(
            raw.functions.bots.EditProfileWidgetData(
                public_data=public_data,
                cache_time=cache_time
            )
        )
