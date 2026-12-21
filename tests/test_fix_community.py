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
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pyrogram
from pyrogram import raw, types
from pyrogram.storage import get_input_peer

COMMUNITY_ID = 5
COMMUNITY_CHAT_ID = -1000000000005


def make_client():
    return SimpleNamespace(me=None, fetch_stories=False, invoke=AsyncMock())


def make_community():
    return raw.types.Community(
        id=COMMUNITY_ID,
        access_hash=99,
        title="community",
        date=1,
        photo=raw.types.ChatPhotoEmpty(),
    )


class PeerStorage:
    def __init__(self):
        self.rows = {}

    async def update_peers(self, peers):
        for peer_id, access_hash, peer_type, _ in peers:
            self.rows[peer_id] = (peer_id, access_hash, peer_type)

    async def get_peer_by_id(self, peer_id):
        if peer_id not in self.rows:
            raise KeyError(peer_id)

        return get_input_peer(*self.rows[peer_id])


def test_parsed_community_chat_uses_channel_form_id():
    chat = types.Chat._parse_chat(make_client(), make_community())
    assert chat.id == COMMUNITY_CHAT_ID


def test_community_object_uses_channel_form_id():
    assert types.Community._parse(make_client(), make_community()).id == COMMUNITY_CHAT_ID


def test_community_join_action_uses_channel_form_id():
    action = raw.types.MessageActionChatJoinedViaCommunity(community_id=COMMUNITY_ID)
    parsed = types.CommunityChatJoined._parse(make_client(), action, {COMMUNITY_ID: make_community()})
    assert parsed.community_id == COMMUNITY_CHAT_ID
    assert parsed.community.id == COMMUNITY_CHAT_ID


def test_community_added_action_uses_channel_form_id():
    action = raw.types.MessageActionChangeCommunity(community_id=COMMUNITY_ID)
    parsed = types.CommunityChatAdded._parse(make_client(), action, {COMMUNITY_ID: make_community()})
    assert parsed.community_id == COMMUNITY_CHAT_ID


def test_dialog_peer_of_community_matches_service_action_id():
    client = make_client()
    chats = {COMMUNITY_ID: make_community()}
    action = raw.types.MessageActionChatJoinedViaCommunity(community_id=COMMUNITY_ID)

    joined = types.CommunityChatJoined._parse(client, action, chats)
    chat = types.Chat._parse_dialog(client, raw.types.PeerChannel(channel_id=COMMUNITY_ID), {}, chats)

    assert chat.id == joined.community_id == COMMUNITY_CHAT_ID


def test_seen_community_resolves_to_input_channel_with_access_hash():
    storage = PeerStorage()
    client = SimpleNamespace(storage=storage, is_connected=True, invoke=AsyncMock())

    asyncio.run(pyrogram.Client.fetch_peers(client, [make_community()]))
    peer = asyncio.run(pyrogram.Client.resolve_peer(client, COMMUNITY_CHAT_ID))

    assert isinstance(peer, raw.types.InputPeerChannel)
    assert peer.channel_id == COMMUNITY_ID
    assert peer.access_hash == 99
    client.invoke.assert_not_called()
