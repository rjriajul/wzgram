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
from pyrogram import utils
from pyrogram import raw, types


class GetBotProfileWidgetPublicData:
    async def get_bot_profile_widget_public_data(
        self: "pyrogram.Client",
        bot_user_id: Union[int, str]
    ) -> "types.WidgetPublicData":
        """Get the public data of the widget shown in a bot's profile.

        .. include:: /_includes/usable-by/users.rst

        Parameters:
            bot_user_id (``int`` | ``str``):
                Unique identifier (int) or username (str) of the bot.

        Returns:
            :obj:`~pyrogram.types.WidgetPublicData`: The data and how long to wait before asking again.

        Example:
            .. code-block:: python

                public = await app.get_bot_profile_widget_public_data("examplebot")
                print(public.data, public.poll_period)
        """
        r = await self.invoke(
            raw.functions.bots.GetProfileWidgetPublicData(
                bot=utils.input_peer_to_input_user(await self.resolve_peer(bot_user_id)),
                hash=0
            )
        )

        return types.WidgetPublicData._parse(r)
