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
import json
from types import SimpleNamespace

import pytest

import pyrogram
from pyrogram import enums, raw, types

PEER = raw.types.InputPeerUser(user_id=1, access_hash=1)


class _Session:
    def __init__(self):
        self.queries = []

    async def invoke(self, query, **kwargs):
        self.queries.append(query)
        return True


class _Client:
    send_chat_action = pyrogram.Client.send_chat_action

    def __init__(self):
        self.name = "test"
        self.session = _Session()

    async def resolve_peer(self, chat_id):
        return PEER

    async def invoke(self, query, **kwargs):
        return await self.session.invoke(query, **kwargs)

    @property
    def sent(self):
        return self.session.queries


def _send(client, action, **kwargs):
    return asyncio.run(client.send_chat_action(1, action, **kwargs))


def _sent_action(client):
    assert len(client.sent) == 1
    return client.sent[0].action


def test_plain_action_request_is_unchanged():
    client = _Client()
    _send(client, enums.ChatAction.TYPING)

    expected = raw.functions.messages.SetTyping(
        peer=PEER,
        action=raw.types.SendMessageTypingAction(),
        top_msg_id=None
    )

    assert client.sent[0].write() == expected.write()


def test_plain_upload_action_request_is_unchanged():
    client = _Client()
    _send(client, enums.ChatAction.UPLOAD_PHOTO)

    expected = raw.functions.messages.SetTyping(
        peer=PEER,
        action=raw.types.SendMessageUploadPhotoAction(progress=0),
        top_msg_id=None
    )

    assert client.sent[0].write() == expected.write()


@pytest.mark.parametrize("action,raw_type", [
    (enums.ChatAction.UPLOAD_VIDEO, raw.types.SendMessageUploadVideoAction),
    (enums.ChatAction.UPLOAD_DOCUMENT, raw.types.SendMessageUploadDocumentAction),
    (enums.ChatAction.IMPORT_HISTORY, raw.types.SendMessageHistoryImportAction),
])
def test_progress_is_sent_for_progress_actions(action, raw_type):
    client = _Client()
    _send(client, action, progress=42)

    sent = _sent_action(client)
    assert type(sent) is raw_type
    assert sent.progress == 42


def test_progress_defaults_to_zero():
    client = _Client()
    _send(client, enums.ChatAction.UPLOAD_AUDIO)

    assert _sent_action(client).progress == 0


@pytest.mark.parametrize("progress", [-1, 101])
def test_progress_out_of_range_raises(progress):
    client = _Client()

    with pytest.raises(ValueError):
        _send(client, enums.ChatAction.UPLOAD_VIDEO, progress=progress)

    assert client.sent == []


def test_emoji_interaction_writes_raw_constructor_with_fields():
    client = _Client()
    _send(
        client,
        enums.ChatAction.EMOJI_INTERACTION,
        emoji="👍",
        message_id=77,
        interaction={"v": 1, "k": "x"}
    )

    sent = _sent_action(client)
    assert type(sent) is raw.types.SendMessageEmojiInteraction
    assert sent.emoticon == "👍"
    assert sent.msg_id == 77
    assert type(sent.interaction) is raw.types.DataJSON
    assert json.loads(sent.interaction.data) == {"v": 1, "k": "x"}


def test_emoji_interaction_str_interaction_is_sent_as_is():
    client = _Client()
    _send(
        client,
        enums.ChatAction.EMOJI_INTERACTION,
        emoji="🎉",
        message_id=5,
        interaction='{"raw": true}'
    )

    assert _sent_action(client).interaction.data == '{"raw": true}'


@pytest.mark.parametrize("kwargs", [
    {"message_id": 1, "interaction": {}},
    {"emoji": "👍", "interaction": {}},
    {"emoji": "👍", "message_id": 1},
])
def test_emoji_interaction_missing_required_args_raises(kwargs):
    client = _Client()

    with pytest.raises(ValueError):
        _send(client, enums.ChatAction.EMOJI_INTERACTION, **kwargs)

    assert client.sent == []


def test_emoji_interaction_seen_writes_raw_constructor_with_emoticon():
    client = _Client()
    _send(client, enums.ChatAction.EMOJI_INTERACTION_SEEN, emoji="🔥")

    sent = _sent_action(client)
    assert type(sent) is raw.types.SendMessageEmojiInteractionSeen
    assert sent.emoticon == "🔥"


def test_emoji_interaction_seen_missing_emoji_raises():
    client = _Client()

    with pytest.raises(ValueError):
        _send(client, enums.ChatAction.EMOJI_INTERACTION_SEEN)

    assert client.sent == []


def test_reply_chat_action_forwards_new_kwargs():
    client = _Client()
    message = SimpleNamespace(
        _client=client,
        chat=SimpleNamespace(id=1),
        business_connection_id=None
    )

    asyncio.run(types.Message.reply_chat_action(
        message,
        enums.ChatAction.EMOJI_INTERACTION,
        emoji="👍",
        message_id=9,
        interaction={"v": 2}
    ))

    sent = _sent_action(client)
    assert type(sent) is raw.types.SendMessageEmojiInteraction
    assert sent.msg_id == 9
    assert json.loads(sent.interaction.data) == {"v": 2}


def test_reply_chat_action_forwards_progress():
    client = _Client()
    message = SimpleNamespace(
        _client=client,
        chat=SimpleNamespace(id=1),
        business_connection_id=None
    )

    asyncio.run(types.Message.reply_chat_action(message, enums.ChatAction.UPLOAD_VIDEO, progress=63))

    assert _sent_action(client).progress == 63
