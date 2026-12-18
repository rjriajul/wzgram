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
from pyrogram import raw, types


class ReportNewsfeedSponsoredMessage:
    async def report_newsfeed_sponsored_message(
        self: "pyrogram.Client",
        message_id: bytes,
        option_id: Optional[bytes] = None
    ) -> "types.SponsoredMessageReportResult":
        """Report a sponsored message of the newsfeed to Telegram moderators.

        .. include:: /_includes/usable-by/users.rst

        Parameters:
            message_id (``bytes``):
                Identifier of the sponsored message, from its *id* field.

            option_id (``bytes``, *optional*):
                Identifier of the chosen report option.
                Leave it out for the first request.

        Returns:
            :obj:`~pyrogram.types.SponsoredMessageReportResult`: The result, or the options to choose from.

        Example:
            .. code-block:: python

                result = await app.report_newsfeed_sponsored_message(ad.id)

                if result.options:
                    await app.report_newsfeed_sponsored_message(ad.id, result.options[0].id)
        """
        r = await self.invoke(
            raw.functions.messages.ReportSponsoredMessage(
                random_id=message_id,
                option=option_id or b""
            )
        )

        return types.SponsoredMessageReportResult._parse(r)
