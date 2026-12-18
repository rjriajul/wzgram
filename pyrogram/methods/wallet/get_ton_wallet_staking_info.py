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
from pyrogram import raw, types


class GetTonWalletStakingInfo:
    async def get_ton_wallet_staking_info(
        self: "pyrogram.Client"
    ) -> "types.TonWalletStakingInfo":
        """Get the staking information of the current user's TON wallet.

        The information can be up to two minutes old.

        .. include:: /_includes/usable-by/users.rst

        Returns:
            :obj:`~pyrogram.types.TonWalletStakingInfo`: The staking information.

        Example:
            .. code-block:: python

                info = await app.get_ton_wallet_staking_info()
                print(info.staked_amount, info.annual_rate)
        """
        return types.TonWalletStakingInfo._parse(await self.invoke(raw.functions.wallet.GetStakingInfo()))
