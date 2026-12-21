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
from pyrogram.file_id import FileId, FileType


def make_client():
    return SimpleNamespace(me=None, fetch_stories=False, invoke=AsyncMock())


def test_parse_chat_user_empty_is_none():
    assert types.Chat._parse_chat(make_client(), raw.types.UserEmpty(id=5)) is None


def test_community_forbidden_is_banned():
    chat = types.Chat._parse_chat(make_client(), raw.types.CommunityForbidden(id=7, title="t"))
    assert chat.is_banned is True
    assert chat.id == -1000000000007


def test_story_channel_peer_ignores_colliding_user():
    users = {10: raw.types.User(id=10, first_name="u")}
    chats = {10: raw.types.ChannelForbidden(id=10, access_hash=1, title="c")}
    story = asyncio.run(types.Story._parse(
        make_client(), raw.types.StoryItemDeleted(id=1), raw.types.PeerChannel(channel_id=10), users, chats
    ))
    assert story.from_user is None
    assert story.sender_chat.title == "c"


def make_media_poll(answer_added_by, voter):
    poll = raw.types.Poll(
        id=1, question=raw.types.TextWithEntities(text="q", entities=[]),
        answers=[raw.types.PollAnswer(
            text=raw.types.TextWithEntities(text="a", entities=[]), option=b"0", added_by=answer_added_by, date=1
        )],
        hash=0,
    )
    results = raw.types.PollResults(
        results=[raw.types.PollAnswerVoters(option=b"0", voters=1, recent_voters=[voter])], total_voters=1
    )
    return raw.types.MessageMediaPoll(poll=poll, results=results)


def test_poll_peers_resolve_by_type():
    users = {10: raw.types.User(id=10, first_name="u")}
    chats = {10: raw.types.ChannelForbidden(id=10, access_hash=1, title="c")}
    media = make_media_poll(raw.types.PeerUser(user_id=10), raw.types.PeerChannel(channel_id=10))
    poll = asyncio.run(types.Poll._parse(make_client(), media, users=users, chats=chats))
    option = poll.options[0]
    assert option.recent_voters[0].title == "c"
    assert option.added_by_user.first_name == "u"
    assert option.added_by_chat is None


def test_channel_location_empty_geo():
    loc = raw.types.ChannelLocation(geo_point=raw.types.GeoPointEmpty(), address="x")
    assert types.Location._parse(loc) is None


def test_gift_original_details_returns_chats():
    users = {10: raw.types.User(id=10, first_name="u")}
    chats = {10: raw.types.ChannelForbidden(id=10, access_hash=1, title="c")}
    attr = raw.types.StarGiftAttributeOriginalDetails(
        recipient_id=raw.types.PeerUser(user_id=10), date=0, sender_id=raw.types.PeerChannel(channel_id=10)
    )
    details = asyncio.run(types.UpgradedGiftOriginalDetails._parse(make_client(), attr, users, chats))
    assert isinstance(details.sender, types.Chat) and details.sender.title == "c"
    assert isinstance(details.receiver, types.Chat) and details.receiver.first_name == "u"


def test_set_chat_username_channel_from_message():
    import pyrogram
    peer = raw.types.InputPeerChannelFromMessage(peer=raw.types.InputPeerEmpty(), msg_id=3, channel_id=9)
    client = SimpleNamespace(resolve_peer=AsyncMock(return_value=peer), invoke=AsyncMock(return_value=True))
    assert asyncio.run(pyrogram.Client.set_chat_username(client, -1009, "x")) is True
    sent = client.invoke.call_args.args[0]
    assert isinstance(sent.channel, raw.types.InputChannelFromMessage)


def test_premium_sticker_animation_points_at_the_effect_file():
    document = raw.types.Document(
        id=11, access_hash=12, file_reference=b"r", date=1, mime_type="image/webp", size=1000, dc_id=2,
        attributes=[], thumbs=[],
        video_thumbs=[raw.types.VideoSize(type="f", w=512, h=512, size=50000)],
    )
    attributes = {raw.types.DocumentAttributeFilename: raw.types.DocumentAttributeFilename(file_name="s.webp")}
    client = SimpleNamespace(fetch_stickers=False)
    sticker = asyncio.run(types.Sticker._parse(client, document, attributes))
    effect = FileId.decode(sticker.premium_animation.file_id)
    assert effect.file_type == FileType.THUMBNAIL
    assert effect.thumbnail_size == "f"
    assert sticker.premium_animation.file_size == 50000
