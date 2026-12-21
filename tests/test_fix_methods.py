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

import asyncio

import pytest

from pyrogram import enums, raw, types, utils
from pyrogram.methods.auth.send_phone_number_code import SendPhoneNumberCode
from pyrogram.methods.bots import get_game_high_scores as ghs_module
from pyrogram.methods.bots import set_game_score as sgs_module
from pyrogram.methods.bots.create_invoice_link import CreateInvoiceLink
from pyrogram.methods.bots.send_invoice import SendInvoice
from pyrogram.methods.ephemeral.as_ephemeral import as_ephemeral
from pyrogram.parser.parser import Parser
from pyrogram.session.session import Session


class _Captured(Exception):
    pass


class _Client:
    api_id = 1
    api_hash = "hash"
    parse_mode = enums.ParseMode.DEFAULT
    sleep_threshold = 10
    test_mode = False

    def __init__(self):
        self.queries = []

    def rnd_id(self):
        return 1

    @property
    def parser(self):
        return Parser(self)

    async def resolve_peer(self, peer_id):
        return raw.types.InputPeerUser(user_id=1, access_hash=2)

    async def invoke(self, query, *args, **kwargs):
        self.queries.append(query)
        raise _Captured


async def test_failed_ack_flush_keeps_the_ids_owed():
    session = Session.__new__(Session)
    session.pending_acks = {1, 2, 3}
    session._handler_lock = asyncio.Lock()

    async def send(*args, **kwargs):
        raise OSError("down")

    session.send = send

    with pytest.raises(OSError):
        await session.flush_acks()

    assert session.pending_acks == {1, 2, 3}


def _invoice_kwargs():
    return dict(
        title="t", description="d", payload="p", currency="USD",
        prices=[types.LabeledPrice(label="x", amount=100)], provider_token="tok",
        max_tip_amount=50,
    )


async def test_send_invoice_with_only_max_tip_amount_writes():
    client = _Client()
    with pytest.raises(_Captured):
        await SendInvoice.send_invoice(client, chat_id=1, **_invoice_kwargs())
    client.queries[0].write()


async def test_create_invoice_link_with_only_max_tip_amount_writes():
    client = _Client()
    with pytest.raises(_Captured):
        await CreateInvoiceLink.create_invoice_link(client, **_invoice_kwargs())
    client.queries[0].write()


async def test_send_phone_number_code_with_only_token_writes():
    client = _Client()
    with pytest.raises(_Captured):
        await SendPhoneNumberCode.send_phone_number_code(client, "+1000", token="abc")
    client.queries[0].write()


def _send_message():
    return raw.functions.messages.SendMessage(
        peer=raw.types.InputPeerUser(user_id=1, access_hash=2),
        message="hi", random_id=1,
    )


async def test_as_ephemeral_with_only_callback_query_id_targets_empty_user():
    params = types.EphemeralMessageParameters(callback_query_id="5")
    request = await as_ephemeral(_Client(), params, _send_message())
    assert isinstance(request.receiver_id, raw.types.InputUserEmpty)
    request.write()


async def test_as_ephemeral_without_receiver_or_query_raises():
    with pytest.raises(ValueError):
        await as_ephemeral(_Client(), types.EphemeralMessageParameters(), _send_message())


def _inline_id(dc_id):
    return utils.pack_inline_message_id(
        raw.types.InputBotInlineMessageID(dc_id=dc_id, id=7, access_hash=8)
    )


@pytest.mark.parametrize("module,call", [
    (ghs_module, lambda c, i: ghs_module.GetGameHighScores.get_game_high_scores(c, 1, inline_message_id=i)),
    (sgs_module, lambda c, i: sgs_module.SetGameScore.set_game_score(c, 1, 10, inline_message_id=i)),
])
async def test_inline_game_calls_route_to_the_message_dc(monkeypatch, module, call):
    routed = []

    async def invoke_inline(client, dc_id, query, *args, **kwargs):
        routed.append((dc_id, query))
        raise _Captured

    monkeypatch.setattr(module, "invoke_inline", invoke_inline)

    with pytest.raises(_Captured):
        await call(_Client(), _inline_id(4))

    assert routed[0][0] == 4


async def test_game_calls_without_a_target_raise():
    with pytest.raises(ValueError):
        await ghs_module.GetGameHighScores.get_game_high_scores(_Client(), 1)
    with pytest.raises(ValueError):
        await sgs_module.SetGameScore.set_game_score(_Client(), 1, 10)
