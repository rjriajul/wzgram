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
from typing import Optional

from pyrogram import raw, utils

from ..object import Object


class TonWalletStakingInfo(Object):
    """Staking information of the current user's TON wallet.

    Parameters:
        is_halted (``bool``):
            True, if staking operations are halted.

        are_deposits_closed (``bool``):
            True, if new deposits are closed.

        annual_rate (``float``):
            Estimated yearly rate as a fraction. For example, 0.114 means 11.4% per year.

        staked_amount (``int``):
            Amount currently staked, in the smallest units of the cryptocurrency.

        available_amount (``int``):
            Staked amount that can be withdrawn right away, in the smallest units of the cryptocurrency.

        pending_amount (``int``):
            Amount of pending withdrawals, in the smallest units of the cryptocurrency.

        round_close_date (:py:obj:`~datetime.datetime`, *optional*):
            Date when the current staking round closes.
    """

    def __init__(
        self,
        *,
        is_halted: bool,
        are_deposits_closed: bool,
        annual_rate: float,
        staked_amount: int,
        available_amount: int,
        pending_amount: int,
        round_close_date: Optional[datetime] = None
    ):
        super().__init__()

        self.is_halted = is_halted
        self.are_deposits_closed = are_deposits_closed
        self.annual_rate = annual_rate
        self.staked_amount = staked_amount
        self.available_amount = available_amount
        self.pending_amount = pending_amount
        self.round_close_date = round_close_date

    @staticmethod
    def _parse(info: "raw.types.wallet.StakingInfo") -> "TonWalletStakingInfo":
        return TonWalletStakingInfo(
            is_halted=bool(info.halted),
            are_deposits_closed=bool(info.deposits_closed),
            annual_rate=info.apr,
            staked_amount=info.staked,
            available_amount=info.available,
            pending_amount=info.pending_ton,
            round_close_date=utils.timestamp_to_datetime(info.round_closes_at)
        )


class TonWalletStakingTransaction(Object):
    """A prepared transaction that stakes or unstakes Grams.

    Parameters:
        destination_address (``str``):
            Address the transaction must be sent to.

        gram_amount (``int``):
            Amount to attach to the transaction, in the smallest units of the cryptocurrency.

        body (``bytes``):
            Payload of the transaction.
    """

    def __init__(self, *, destination_address: str, gram_amount: int, body: bytes):
        super().__init__()

        self.destination_address = destination_address
        self.gram_amount = gram_amount
        self.body = body

    @staticmethod
    def _parse(transaction: "raw.types.wallet.StakingPrepared") -> "TonWalletStakingTransaction":
        return TonWalletStakingTransaction(
            destination_address=transaction.destination,
            gram_amount=transaction.value,
            body=transaction.body
        )
