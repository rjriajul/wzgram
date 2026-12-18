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


class GetTonWalletStakeTransaction:
    async def get_ton_wallet_stake_transaction(
        self: "pyrogram.Client",
        amount: int = 0,
        stake_all: bool = False
    ) -> "types.TonWalletStakingTransaction":
        """Prepare a transaction that stakes Grams from the current user's TON wallet.

        The transaction is only prepared. It must still be signed and sent from the wallet.

        .. include:: /_includes/usable-by/users.rst

        Parameters:
            amount (``int``, *optional*):
                Amount to stake, in the smallest units of the cryptocurrency.
                Must be more than 1000000000. Ignored if *stake_all* is True.

            stake_all (``bool``, *optional*):
                Pass True to stake the whole balance, keeping what a later withdrawal needs.

        Returns:
            :obj:`~pyrogram.types.TonWalletStakingTransaction`: The prepared transaction.

        Example:
            .. code-block:: python

                transaction = await app.get_ton_wallet_stake_transaction(5_000_000_000)
        """
        r = await self.invoke(
            raw.functions.wallet.Stake(
                amount=0 if stake_all else amount,
                stake_all=stake_all
            )
        )

        return types.TonWalletStakingTransaction._parse(r)
