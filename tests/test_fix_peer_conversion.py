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

from unittest.mock import AsyncMock, MagicMock

import pytest

import pyrogram
from pyrogram import errors, raw, utils
from pyrogram.methods.chats.get_chat import GetChat
from pyrogram.methods.chats.leave_chat import LeaveChat
from pyrogram.methods.stories.edit_story_privacy import EditStoryPrivacy
from pyrogram.methods.users.get_users import GetUsers
from pyrogram.parser.html import HTML


class StubClient(GetUsers, GetChat, LeaveChat):
    INVITE_LINK_RE = pyrogram.Client.INVITE_LINK_RE

    def __init__(self, peers=None, invoke_result=None):
        self.peers = peers or {}
        self.resolved = []
        self.invoke = AsyncMock(return_value=invoke_result)

    async def resolve_peer(self, peer_id):
        self.resolved.append(peer_id)
        return self.peers[peer_id]


def test_input_peer_to_input_user_maps_peer_kinds():
    assert isinstance(
        utils.input_peer_to_input_user(raw.types.InputPeerUser(user_id=1, access_hash=2)),
        raw.types.InputUser
    )
    assert isinstance(
        utils.input_peer_to_input_user(raw.types.InputPeerSelf()),
        raw.types.InputUserSelf
    )
    from_message = raw.types.InputPeerUserFromMessage(
        peer=raw.types.InputPeerChannel(channel_id=3, access_hash=4), msg_id=5, user_id=6
    )
    converted = utils.input_peer_to_input_user(from_message)
    assert isinstance(converted, raw.types.InputUserFromMessage)
    assert converted.user_id == 6
    assert converted.msg_id == 5


def test_input_peer_to_input_user_passes_through_other_values():
    user = raw.types.InputUser(user_id=1, access_hash=2)
    self_user = raw.types.InputUserSelf()
    empty = raw.types.InputUserEmpty()
    channel = raw.types.InputPeerChannel(channel_id=3, access_hash=4)
    chat = raw.types.InputPeerChat(chat_id=7)

    assert utils.input_peer_to_input_user(user) is user
    assert utils.input_peer_to_input_user(self_user) is self_user
    assert utils.input_peer_to_input_user(empty) is empty
    assert utils.input_peer_to_input_user(channel) is channel
    assert utils.input_peer_to_input_user(chat) is chat


def test_input_peer_to_input_channel_maps_peer_kinds():
    assert isinstance(
        utils.input_peer_to_input_channel(raw.types.InputPeerChannel(channel_id=3, access_hash=4)),
        raw.types.InputChannel
    )
    from_message = raw.types.InputPeerChannelFromMessage(
        peer=raw.types.InputPeerChannel(channel_id=3, access_hash=4), msg_id=5, channel_id=3
    )
    converted = utils.input_peer_to_input_channel(from_message)
    assert isinstance(converted, raw.types.InputChannelFromMessage)
    assert converted.channel_id == 3
    assert converted.msg_id == 5


def test_input_peer_to_input_channel_passes_through_other_values():
    channel = raw.types.InputChannel(channel_id=3, access_hash=4)
    user = raw.types.InputPeerUser(user_id=1, access_hash=2)
    assert utils.input_peer_to_input_channel(channel) is channel
    assert utils.input_peer_to_input_channel(user) is user


@pytest.mark.asyncio
async def test_get_users_converts_peers_and_drops_user_empty():
    user_peer = raw.types.InputPeerUser(user_id=1, access_hash=10)
    client = StubClient(peers={1: user_peer, 2: raw.types.InputPeerUser(user_id=2, access_hash=20)})
    client.invoke.return_value = [
        raw.types.User(id=1, access_hash=10, first_name="A"),
        raw.types.UserEmpty(id=2),
    ]

    result = await client.get_users([1, 2])

    request = client.invoke.call_args.args[0]
    assert all(isinstance(p, raw.types.InputUser) for p in request.id)
    assert [u.id for u in result] == [1]


@pytest.mark.asyncio
async def test_get_chat_raises_peer_id_invalid_on_empty_answer():
    client = StubClient(peers={5: raw.types.InputPeerChannel(channel_id=3, access_hash=4)},
                        invoke_result=raw.types.messages.Chats(chats=[]))

    with pytest.raises(errors.PeerIdInvalid):
        await client.get_chat(5, force_full=False)


@pytest.mark.asyncio
async def test_leave_chat_resolves_peer_once():
    peer = raw.types.InputPeerChannel(channel_id=3, access_hash=4)
    client = StubClient(peers={-100: peer}, invoke_result=None)

    await client.leave_chat(-100)

    assert client.resolved == [-100]
    request = client.invoke.call_args.args[0]
    assert isinstance(request, raw.functions.channels.LeaveChannel)
    assert isinstance(request.channel, raw.types.InputChannel)


@pytest.mark.asyncio
async def test_text_mention_write_converts_peer_from_message():
    peer = raw.types.InputPeerUserFromMessage(
        peer=raw.types.InputPeerChannel(channel_id=3, access_hash=4), msg_id=5, user_id=6
    )
    client = StubClient(peers={6: peer})
    entity = pyrogram.types.MessageEntity(
        client=client,
        type=pyrogram.enums.MessageEntityType.TEXT_MENTION,
        offset=0,
        length=1,
        user=pyrogram.types.User(id=6)
    )

    written = await entity.write()

    assert isinstance(written, raw.types.InputMessageEntityMentionName)
    assert isinstance(written.user_id, raw.types.InputUserFromMessage)
    assert written.user_id.user_id == 6


@pytest.mark.asyncio
async def test_html_text_mention_link_converts_peer_to_input_user():
    client = StubClient(peers={123: raw.types.InputPeerUser(user_id=123, access_hash=9)})

    parsed = await HTML(client).parse('<a href="tg://user?id=123">x</a>')

    mentions = [e for e in parsed["entities"] if isinstance(e, raw.types.InputMessageEntityMentionName)]
    assert len(mentions) == 1
    assert isinstance(mentions[0].user_id, raw.types.InputUser)
    assert mentions[0].user_id.user_id == 123


class StubStoryClient(EditStoryPrivacy):
    def __init__(self, peers):
        self.peers = {"me": raw.types.InputPeerSelf(), **peers}
        self.invoke = AsyncMock(return_value=MagicMock(updates=[]))

    async def resolve_peer(self, peer_id):
        return self.peers[peer_id]


@pytest.mark.asyncio
async def test_edit_story_privacy_selected_users_sends_chat_ids_and_no_empty_peer():
    client = StubStoryClient(peers={
        1: raw.types.InputPeerUser(user_id=1, access_hash=10),
        7: raw.types.InputPeerChat(chat_id=7),
        8: raw.types.InputPeerChannel(channel_id=8, access_hash=20),
    })

    await client.edit_story_privacy(
        "me", 3, pyrogram.enums.StoriesPrivacyRules.SELECTED_USERS, allowed_users=[1, 7, 8]
    )

    rules = client.invoke.call_args.args[0].privacy_rules
    users_rule = next(r for r in rules if isinstance(r, raw.types.InputPrivacyValueAllowUsers))
    chats_rule = next(r for r in rules if isinstance(r, raw.types.InputPrivacyValueAllowChatParticipants))
    assert [type(u) for u in users_rule.users] == [raw.types.InputUser]
    assert chats_rule.chats == [7, 8]


@pytest.mark.asyncio
async def test_edit_story_privacy_selected_users_without_list_sends_empty_users():
    client = StubStoryClient(peers={})

    await client.edit_story_privacy("me", 3, pyrogram.enums.StoriesPrivacyRules.SELECTED_USERS)

    rules = client.invoke.call_args.args[0].privacy_rules
    assert len(rules) == 1
    assert isinstance(rules[0], raw.types.InputPrivacyValueAllowUsers)
    assert rules[0].users == []
