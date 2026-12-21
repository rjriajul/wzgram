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

from unittest.mock import AsyncMock

import pytest

import pyrogram
from pyrogram import enums, raw, types, utils


def make_client(fetch_replies: bool = True) -> pyrogram.Client:
    client = pyrogram.Client("message_parse", api_id=1, api_hash="0" * 32, in_memory=True)
    client.fetch_replies = fetch_replies
    client.get_messages = AsyncMock(return_value=None)
    return client


def raw_user(user_id: int) -> raw.types.User:
    return raw.types.User(id=user_id, first_name=f"u{user_id}", access_hash=1)


def raw_channel(channel_id: int, megagroup: bool = False) -> raw.types.Channel:
    return raw.types.Channel(
        id=channel_id,
        title=f"c{channel_id}",
        photo=raw.types.ChatPhotoEmpty(),
        date=0,
        access_hash=1,
        broadcast=not megagroup,
        megagroup=megagroup
    )


def raw_group(chat_id: int) -> raw.types.Chat:
    return raw.types.Chat(
        id=chat_id,
        title=f"g{chat_id}",
        photo=raw.types.ChatPhotoEmpty(),
        participants_count=1,
        date=0,
        version=1
    )


def raw_message(**kwargs) -> raw.types.Message:
    fields = dict(id=10, peer_id=raw.types.PeerChannel(channel_id=7), date=0, message="hi")
    fields.update(kwargs)
    return raw.types.Message(**fields)


def peerless_reply_header() -> raw.types.MessageReplyHeader:
    # A reply to a message in another chat that carries no message id
    return raw.types.MessageReplyHeader(
        reply_to_peer_id=raw.types.PeerChannel(channel_id=8),
        reply_from=raw.types.MessageFwdHeader(date=0)
    )


async def test_parse_messages_skips_reply_header_without_message_id():
    client = make_client()
    messages = raw.types.messages.Messages(
        messages=[raw_message(reply_to=peerless_reply_header())],
        topics=[],
        chats=[raw_channel(7), raw_channel(8)],
        users=[]
    )

    parsed = await utils.parse_messages(client, messages, replies=1)

    assert parsed[0].reply_to_message is None
    client.get_messages.assert_not_awaited()


async def test_reply_header_with_peer_and_no_message_id_is_not_fetched():
    client = make_client()

    message = await types.Message._parse(
        client, raw_message(reply_to=peerless_reply_header()), {}, {7: raw_channel(7), 8: raw_channel(8)}, replies=1
    )

    assert message.reply_to_message is None
    client.get_messages.assert_not_awaited()


@pytest.mark.parametrize("replies", [0, 1])
async def test_message_with_missing_chat_parses_without_chat(replies):
    client = make_client()

    message = await types.Message._parse(
        client, raw_message(reply_to=raw.types.MessageReplyHeader(reply_to_msg_id=5)), {}, {}, replies=replies
    )

    assert message.chat is None
    assert message.reply_to_message_id == 5
    assert message.reply_to_message is None
    client.get_messages.assert_not_awaited()


async def test_service_message_with_missing_chat_parses_without_chat():
    client = make_client()
    message = raw.types.MessageService(
        id=10,
        peer_id=raw.types.PeerChannel(channel_id=7),
        date=0,
        action=raw.types.MessageActionChannelCreate(title="c7")
    )

    parsed = await types.Message._parse(client, message, {}, {}, replies=1)

    assert parsed.chat is None
    assert parsed.service == enums.MessageServiceType.CHANNEL_CHAT_CREATED


async def test_parse_messages_does_not_fetch_replies_without_a_chat():
    client = make_client()
    messages = raw.types.messages.Messages(
        messages=[raw_message(reply_to=raw.types.MessageReplyHeader(reply_to_msg_id=5))],
        topics=[],
        chats=[],
        users=[]
    )

    parsed = await utils.parse_messages(client, messages, replies=1)

    assert parsed[0].chat is None
    client.get_messages.assert_not_awaited()


async def test_channel_post_is_not_attributed_to_user_with_same_id():
    client = make_client(fetch_replies=False)

    message = await types.Message._parse(
        client, raw_message(post=True), {7: raw_user(7)}, {7: raw_channel(7)}, replies=0
    )

    assert message.from_user is None
    assert message.sender_chat.id == -1000000000007
    assert message.sender_chat.type == enums.ChatType.CHANNEL


async def test_group_message_from_missing_user_has_no_sender_chat():
    client = make_client(fetch_replies=False)

    message = await types.Message._parse(
        client,
        raw_message(peer_id=raw.types.PeerChat(chat_id=5), from_id=raw.types.PeerUser(user_id=5)),
        {},
        {5: raw_group(5)},
        replies=0
    )

    assert message.chat.id == -5
    assert message.from_user is None
    assert message.sender_chat is None


async def test_senders_of_well_formed_group_messages_are_unchanged():
    client = make_client(fetch_replies=False)
    chats = {7: raw_channel(7, megagroup=True), 8: raw_channel(8)}

    from_user_message = await types.Message._parse(
        client, raw_message(from_id=raw.types.PeerUser(user_id=3)), {3: raw_user(3)}, chats, replies=0
    )
    from_channel_message = await types.Message._parse(
        client, raw_message(from_id=raw.types.PeerChannel(channel_id=8)), {3: raw_user(3)}, chats, replies=0
    )

    assert from_user_message.from_user.id == 3
    assert from_user_message.sender_chat is None
    assert from_channel_message.from_user is None
    assert from_channel_message.sender_chat.id == -1000000000008


async def test_guest_bot_caller_is_resolved_by_peer_type():
    client = make_client(fetch_replies=False)

    message = await types.Message._parse(
        client,
        raw_message(guestchat_via_from=raw.types.PeerUser(user_id=9)),
        {9: raw_user(9)},
        {7: raw_channel(7), 9: raw_channel(9)},
        replies=0
    )

    assert message.guest_bot_caller_user.id == 9
    assert message.guest_bot_caller_chat is None
