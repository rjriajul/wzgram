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

from pyrogram import raw

from ..object import Object


class WidgetPublicData(Object):
    """Public data of a widget and how often it should be requested again.

    Parameters:
        poll_period (``int``):
            Time in seconds to wait before requesting the data again.

        data (``str``, *optional*):
            The public data. None if Telegram returned no data.
    """

    def __init__(self, *, poll_period: int, data: Optional[str] = None):
        super().__init__()

        self.poll_period = poll_period
        self.data = data

    @staticmethod
    def _parse(result: "raw.base.messages.WidgetPublicData") -> "WidgetPublicData":
        return WidgetPublicData(
            poll_period=result.period,
            data=getattr(result, "data", None)
        )
