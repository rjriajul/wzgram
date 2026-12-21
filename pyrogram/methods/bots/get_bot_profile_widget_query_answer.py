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


class GetBotProfileWidgetQueryAnswer:
    async def get_bot_profile_widget_query_answer(
        self: "pyrogram.Client",
        bot_user_id: Union[int, str],
        query_type: "types.WidgetQueryType",
        data: bytes
    ) -> str:
        """Send a query from the widget in a bot's profile and get the bot's answer.

        Telegram raises an error if the bot does not answer in time.

        .. include:: /_includes/usable-by/users.rst

        Parameters:
            bot_user_id (``int`` | ``str``):
                Unique identifier (int) or username (str) of the bot.

            query_type (:obj:`~pyrogram.types.WidgetQueryType`):
                Type of the query.

            data (``bytes``):
                Data to send with the query.

        Returns:
            ``str``: The answer of the bot. An empty string if the bot sent no data.

        Example:
            .. code-block:: python

                answer = await app.get_bot_profile_widget_query_answer(
                    "examplebot", types.WidgetQueryTypeData(), b"refresh"
                )
        """
        r = await self.invoke(
            raw.functions.bots.GetProfileWidgetQueryAnswer(
                bot=utils.input_peer_to_input_user(await self.resolve_peer(bot_user_id)),
                query_type=query_type.write(),
                data=data
            )
        )

        return r.result or ""
