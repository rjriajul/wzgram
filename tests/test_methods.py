import asyncio
import inspect
import io
import logging
import os
import sys
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import pyrogram
from pyrogram import enums, raw, types, utils
from pyrogram.connection.transport.tcp.tcp import TCP
from pyrogram.filters import create
from pyrogram.file_id import FileId, FileType, ThumbnailSource
from pyrogram.methods.auth.terminate import Terminate
from pyrogram.methods.utilities.stop import Stop
from pyrogram.session import Session
from pyrogram.types import ListenerRegistry
from pyrogram.types.input_content import input_sticker


VIEW_ONCE_TTL = (1 << 31) - 1


class FakeClient:
    def __init__(self, answers=None):
        self.sent = []
        self.answers = list(answers or [])
        self.parse_mode = enums.ParseMode.DEFAULT
        self.sleep_threshold = 10

    async def invoke(self, query, *args, **kwargs):
        self.sent.append(query)

        if self.answers:
            return self.answers.pop(0)

        return raw.types.Updates(updates=[], users=[], chats=[], date=0, seq=0)

    async def resolve_peer(self, peer_id):
        if isinstance(peer_id, int) and peer_id < 0:
            return raw.types.InputPeerChannel(channel_id=-peer_id, access_hash=0)

        return raw.types.InputPeerUser(user_id=peer_id or 1, access_hash=0)

    async def save_file(self, *args, **kwargs):
        return raw.types.InputFile(id=1, parts=1, name="f", md5_checksum="")

    def guess_mime_type(self, name):
        return None

    def rnd_id(self):
        return 1


@pytest.fixture
def no_text(monkeypatch):
    async def parse_text_entities(client, text, parse_mode, entities):
        return {"message": text or "", "entities": None}

    async def get_reply_to(*args, **kwargs):
        return None

    monkeypatch.setattr(utils, "parse_text_entities", parse_text_entities)
    monkeypatch.setattr(utils, "get_reply_to", get_reply_to)


@pytest.mark.asyncio
async def test_a_view_once_photo_gets_the_ttl_that_means_view_once(tmp_path, no_text):
    client = FakeClient()
    photo = tmp_path / "p.jpg"
    photo.write_bytes(b"x")

    await pyrogram.Client.send_photo(client, 7, str(photo), view_once=True)

    assert client.sent[0].media.ttl_seconds == VIEW_ONCE_TTL


@pytest.mark.asyncio
async def test_a_voice_carries_its_waveform_and_ttl(tmp_path, no_text):
    client = FakeClient()
    voice = tmp_path / "v.ogg"
    voice.write_bytes(b"x")

    await pyrogram.Client.send_voice(
        client, 7, str(voice), waveform=b"\x01\x02", view_once=True
    )

    media = client.sent[0].media

    assert media.ttl_seconds == VIEW_ONCE_TTL
    assert media.attributes[0].waveform == b"\x01\x02"


@pytest.mark.asyncio
async def test_a_video_note_without_view_once_keeps_no_ttl(tmp_path, no_text):
    client = FakeClient()
    note = tmp_path / "n.mp4"
    note.write_bytes(b"x")

    await pyrogram.Client.send_video_note(client, 7, str(note))

    assert client.sent[0].media.ttl_seconds is None


@pytest.mark.asyncio
async def test_a_sticker_carries_its_emoji_and_caption(tmp_path, monkeypatch):
    client = FakeClient()
    sticker = tmp_path / "s.webp"
    sticker.write_bytes(b"x")

    async def parse_text_entities(client, text, parse_mode, entities):
        return {"message": text, "entities": None}

    async def get_reply_to(*args, **kwargs):
        return None

    monkeypatch.setattr(utils, "parse_text_entities", parse_text_entities)
    monkeypatch.setattr(utils, "get_reply_to", get_reply_to)

    await pyrogram.Client.send_sticker(
        client, 7, str(sticker), emoji="🔥", caption="hi"
    )

    query = client.sent[0]

    assert query.message == "hi"
    assert any(
        isinstance(a, raw.types.DocumentAttributeSticker) and a.alt == "🔥"
        for a in query.media.attributes
    )


@pytest.mark.asyncio
async def test_history_boundaries_reach_the_request(monkeypatch):
    client = FakeClient()

    async def parse_messages(client, messages, replies=1):
        return []

    monkeypatch.setattr(utils, "parse_messages", parse_messages)

    async for _ in pyrogram.Client.get_chat_history(
        client, 7, min_id=10, max_id=20, reverse=True
    ):
        pass

    query = client.sent[0]

    assert (query.min_id, query.max_id) == (9, 21)
    assert query.offset_id == 10


@pytest.mark.asyncio
async def test_a_reversed_chunk_comes_back_oldest_first(monkeypatch):
    from pyrogram.methods.messages import get_chat_history

    made = [types.Message(id=i) for i in (3, 2, 1)]

    async def parse_messages(client, messages, replies=1):
        return list(made)

    monkeypatch.setattr(utils, "parse_messages", parse_messages)

    messages = await get_chat_history.get_chunk(
        client=FakeClient(), chat_id=7, reverse=True
    )

    assert [m.id for m in messages] == [1, 2, 3]


@pytest.mark.asyncio
async def test_search_boundaries_reach_the_request(monkeypatch):
    client = FakeClient()

    async def parse_messages(client, messages, replies=1):
        return []

    monkeypatch.setattr(utils, "parse_messages", parse_messages)

    when = datetime(2026, 9, 1, tzinfo=timezone.utc)

    async for _ in pyrogram.Client.search_messages(
        client, 7, offset_id=5, min_id=1, max_id=9, min_date=when, max_date=when
    ):
        pass

    query = client.sent[0]

    assert (query.offset_id, query.min_id, query.max_id) == (5, 1, 9)
    assert query.min_date == query.max_date == utils.datetime_to_timestamp(when)


@pytest.mark.asyncio
async def test_the_pinned_message_is_asked_for_by_its_own_type(monkeypatch):
    client = FakeClient([raw.types.messages.Messages(
        messages=[], chats=[], users=[], topics=[]
    )])

    async def parse_messages(client, messages, replies=1, business_connection_id=None):
        return types.List()

    monkeypatch.setattr(utils, "parse_messages", parse_messages)

    await pyrogram.Client.get_messages(client, -7, pinned=True)

    assert isinstance(client.sent[0].id[0], raw.types.InputMessagePinned)


@pytest.mark.asyncio
async def test_the_archive_is_a_folder_id(monkeypatch):
    client = FakeClient([raw.types.messages.Dialogs(
        dialogs=[], messages=[], chats=[], users=[]
    )])

    async for _ in pyrogram.Client.get_dialogs(
        client, exclude_pinned=True, from_archive=True
    ):
        pass

    query = client.sent[0]

    assert (query.exclude_pinned, query.folder_id) == (True, 1)


@pytest.mark.asyncio
async def test_banning_can_also_drop_the_messages_and_the_reactions():
    client = FakeClient()

    await pyrogram.Client.ban_chat_member(
        client, -7, 9, revoke_messages=True, revoke_reactions=True
    )

    kinds = [type(q) for q in client.sent]

    assert raw.functions.channels.DeleteParticipantHistory in kinds
    assert raw.functions.messages.DeleteParticipantReactions in kinds


@pytest.mark.asyncio
async def test_a_chat_without_force_full_asks_for_the_short_one(monkeypatch):
    client = FakeClient([raw.types.messages.Chats(chats=[raw.types.ChatEmpty(id=7)])])
    client.INVITE_LINK_RE = pyrogram.Client.INVITE_LINK_RE

    def parse_chat(client, chat):
        return "short"

    monkeypatch.setattr(types.Chat, "_parse_chat", parse_chat)

    assert await pyrogram.Client.get_chat(client, -7, force_full=False) == "short"
    assert isinstance(client.sent[0], raw.functions.channels.GetChannels)


@pytest.mark.asyncio
async def test_an_emoji_status_for_a_channel_goes_to_the_channel_request():
    client = FakeClient([True])

    await pyrogram.Client.set_emoji_status(client, chat_id=-7)

    assert isinstance(client.sent[0], raw.functions.channels.UpdateEmojiStatus)

    client = FakeClient([True])

    await pyrogram.Client.set_emoji_status(client)

    assert isinstance(client.sent[0], raw.functions.account.UpdateEmojiStatus)


@pytest.mark.asyncio
async def test_a_recaptcha_token_wraps_the_query(monkeypatch):
    class Session:
        def __init__(self):
            self.query = None

        async def invoke(self, query, *args, **kwargs):
            self.query = query

            return raw.types.Updates(updates=[], users=[], chats=[], date=0, seq=0)

    client = pyrogram.Client("t", in_memory=True, api_id=1, api_hash="x")
    client.is_connected = True
    client.session = Session()
    client.rate_limiter = None

    await pyrogram.Client.invoke(
        client, raw.functions.help.GetConfig(), recaptcha_token="tok"
    )

    assert isinstance(client.session.query, raw.functions.InvokeWithReCaptcha)
    assert client.session.query.token == "tok"


@pytest.mark.asyncio
async def test_a_video_is_view_once_too(tmp_path, no_text):
    client = FakeClient()
    video = tmp_path / "v.mp4"
    video.write_bytes(b"x")

    await pyrogram.Client.send_video(client, 7, str(video), view_once=True)

    assert client.sent[0].media.ttl_seconds == VIEW_ONCE_TTL


@pytest.mark.asyncio
async def test_gaps_are_recovered_only_for_the_chats_asked_for(monkeypatch):
    class Storage:
        async def update_state(self, value=None):
            if value is not None:
                return None

            return [(0, 1, 1, 1, 1), (-100, 1, 1, 1, 1)]

    class Client(FakeClient):
        skip_updates = False
        storage = Storage()
        _save_update_state = pyrogram.Client._save_update_state
        _state_marks = {}

    client = Client([raw.types.updates.DifferenceEmpty(date=0, seq=0)])

    await pyrogram.Client.recover_gaps(client, ids=[0])

    assert isinstance(client.sent[0], raw.functions.updates.GetDifference)
    assert len(client.sent) == 1


@pytest.mark.asyncio
async def test_no_matching_chat_recovers_nothing():
    class Storage:
        async def update_state(self, value=None):
            return [(0, 1, 1, 1, 1)] if value is None else None

    class Client(FakeClient):
        skip_updates = False
        storage = Storage()
        _save_update_state = pyrogram.Client._save_update_state
        _state_marks = {}

    client = Client()

    assert await pyrogram.Client.recover_gaps(client, ids=[-999]) == (0, 0)
    assert client.sent == []


@pytest.mark.asyncio
async def test_stopping_can_keep_the_handlers():
    seen = {}

    class Dispatcher:
        async def stop(self, clear_handlers=True):
            seen["clear_handlers"] = clear_handlers

    client = pyrogram.Client("t", in_memory=True, api_id=1, api_hash="x")
    client.is_initialized = True
    client.dispatcher = Dispatcher()

    await client.storage.open()
    await pyrogram.Client.terminate(client, clear_handlers=False)

    assert seen["clear_handlers"] is False


def test_a_raw_update_decorator_carries_its_filters():
    handlers = []

    class Client(pyrogram.Client):
        def add_handler(self, handler, group):
            handlers.append((handler, group))

    client = Client.__new__(Client)
    wanted = create(lambda *args: True)

    @pyrogram.Client.on_raw_update(client, wanted, group=3)
    def handler(*args):
        pass

    assert handlers[0][0].filters is wanted
    assert handlers[0][1] == 3


@pytest.mark.asyncio
async def test_a_contact_note_is_sent_as_formatted_text(monkeypatch):
    client = FakeClient([raw.types.contacts.ImportedContacts(
        imported=[], popular_invites=[], retry_contacts=[],
        users=[raw.types.UserEmpty(id=7)]
    )])

    async def write(self, client):
        return raw.types.TextWithEntities(text=self.text, entities=[])

    monkeypatch.setattr(types.FormattedText, "write", write)
    monkeypatch.setattr(types.User, "_parse", staticmethod(lambda *a: None))

    await pyrogram.Client.add_contact(client, 7, "Foo", note="a note")

    assert client.sent[0].note.text == "a note"


@pytest.mark.asyncio
async def test_a_public_profile_photo_is_the_fallback_one(tmp_path):
    client = FakeClient([True])
    photo = tmp_path / "p.jpg"
    photo.write_bytes(b"x")

    await pyrogram.Client.set_profile_photo(client, photo=str(photo), is_public=True)

    assert client.sent[0].fallback is True


@pytest.mark.asyncio
async def test_a_supergroup_can_be_born_a_forum(monkeypatch):
    client = FakeClient([raw.types.Updates(
        updates=[], users=[], chats=[raw.types.ChatEmpty(id=1)], date=0, seq=0
    )])

    monkeypatch.setattr(types.Chat, "_parse_chat", lambda *a: None)

    await pyrogram.Client.create_supergroup(
        client, "t", is_forum=True, message_auto_delete_time=60, for_import=True
    )

    query = client.sent[0]

    assert (query.forum, query.ttl_period, query.for_import) == (True, 60, True)


@pytest.mark.asyncio
async def test_an_edited_caption_can_be_scheduled(monkeypatch):
    seen = {}

    class Client(FakeClient):
        async def edit_message_text(self, **kwargs):
            seen.update(kwargs)

    when = datetime(2026, 9, 1, tzinfo=timezone.utc)

    await pyrogram.Client.edit_message_caption(Client(), 7, 1, "c", schedule_date=when)

    assert seen["schedule_date"] is when


@pytest.mark.asyncio
async def test_edited_media_carries_the_schedule_and_the_caption_side(tmp_path):
    client = FakeClient()
    when = datetime(2026, 9, 1, tzinfo=timezone.utc)

    photo = tmp_path / "p.jpg"
    photo.write_bytes(b"x")

    client.answers = [
        raw.types.MessageMediaPhoto(
            photo=raw.types.Photo(
                id=1, access_hash=1, file_reference=b"", date=0, sizes=[], dc_id=1
            )
        ),
        raw.types.Updates(updates=[], users=[], chats=[], date=0, seq=0),
    ]

    class Parser:
        async def parse(self, text, parse_mode=None):
            return {"message": text or "", "entities": None}

    client.parser = Parser()

    await pyrogram.Client.edit_message_media(
        client, 7, 1, types.InputMediaPhoto(str(photo)),
        schedule_date=when, show_caption_above_media=True
    )

    query = client.sent[-1]

    assert isinstance(query, raw.functions.messages.EditMessage)
    assert query.schedule_date == utils.datetime_to_timestamp(when)
    assert query.invert_media is True


@pytest.mark.asyncio
async def test_a_screenshot_notification_can_reply_through_parameters(monkeypatch):
    client = FakeClient()

    async def get_reply_to(client, reply_parameters, *args, **kwargs):
        return raw.types.InputReplyToMessage(
            reply_to_msg_id=reply_parameters.message_id
        )

    monkeypatch.setattr(utils, "get_reply_to", get_reply_to)

    await pyrogram.Client.send_screenshot_notification(
        client, 7, reply_parameters=types.ReplyParameters(message_id=11)
    )

    assert client.sent[0].reply_to.reply_to_msg_id == 11


@pytest.mark.asyncio
async def test_an_ephemeral_edit_can_point_at_a_link_preview(monkeypatch):
    client = FakeClient()

    async def parse_text_entities(client, text, parse_mode, entities):
        return {"message": text, "entities": None}

    monkeypatch.setattr(utils, "parse_text_entities", parse_text_entities)

    await pyrogram.Client.edit_ephemeral_message_text(
        client, 7, 8, 9, "hi",
        link_preview_options=types.LinkPreviewOptions(
            url="https://example.com", prefer_large_media=True
        )
    )

    media = client.sent[0].media

    assert isinstance(media, raw.types.InputMediaWebPage)
    assert media.url == "https://example.com"
    assert media.force_large_media is True


@pytest.mark.asyncio
async def test_a_block_document_lands_in_the_document_vector():
    class Uploading(FakeClient):
        async def invoke(self, query, *args, **kwargs):
            self.sent.append(query)

            return raw.types.MessageMediaDocument(
                document=raw.types.Document(
                    id=222, access_hash=1, file_reference=b"fr", date=0,
                    mime_type="application/pdf", size=1, dc_id=2, attributes=[]
                )
            )

        async def save_file(self, *args, **kwargs):
            return raw.types.InputFile(id=1, parts=1, name="f.pdf", md5_checksum="")

    client = Uploading()

    message = types.InputRichMessage(
        blocks=[types.InputRichBlockDocument(document=types.InputMediaDocument("README.md"))]
    )

    written = await utils.build_input_rich_message(client, message)

    assert written.blocks[0].document_id == 222
    assert [d.id for d in written.documents] == [222]
    assert written.photos is None


@pytest.mark.asyncio
async def test_a_login_code_carries_the_recaptcha_token(monkeypatch):
    seen = {}

    class Client(FakeClient):
        phone_number = "+100"
        api_id = 1
        api_hash = "x"
        app_version = "x"
        device_model = "x"
        system_version = "x"
        lang_code = "en"
        lang_pack = ""
        system_lang_code = "en"

        async def invoke(self, query, *args, **kwargs):
            seen["token"] = kwargs.get("recaptcha_token")

            return raw.types.auth.SentCode(
                type=raw.types.auth.SentCodeTypeApp(length=5),
                phone_code_hash="h"
            )

    monkeypatch.setattr(types.SentCode, "_parse", staticmethod(lambda r: r))

    await pyrogram.Client.send_phone_number_code(
        Client(), "+100", recaptcha_token="tok"
    )

    assert seen["token"] == "tok"


@pytest.mark.parametrize(
    "block,field,kwarg",
    [
        ("InputRichBlockVideo", "video_id", "video"),
        ("InputRichBlockAnimation", "video_id", "animation"),
        ("InputRichBlockAudio", "audio_id", "audio"),
        ("InputRichBlockVoiceNote", "audio_id", "voice"),
    ],
)
@pytest.mark.asyncio
async def test_every_document_block_uploads_what_it_was_given(block, field, kwarg):
    class Uploading(FakeClient):
        async def invoke(self, query, *args, **kwargs):
            self.sent.append(query)

            return raw.types.MessageMediaDocument(
                document=raw.types.Document(
                    id=333, access_hash=1, file_reference=b"fr", date=0,
                    mime_type="video/mp4", size=1, dc_id=2, attributes=[]
                )
            )

        async def save_file(self, *args, **kwargs):
            return raw.types.InputFile(id=1, parts=1, name="f", md5_checksum="")

    client = Uploading()

    message = types.InputRichMessage(
        blocks=[
            getattr(types, block)(**{kwarg: types.InputMediaDocument("README.md")})
        ]
    )

    written = await utils.build_input_rich_message(client, message)

    assert getattr(written.blocks[0], field) == 333
    assert [d.id for d in written.documents] == [333]


def _reply_markup_on_the_wire(client: FakeClient) -> raw.base.ReplyMarkup | None:
    """The captured request's `reply_markup`, read back from the bytes it serializes to."""
    assert client.sent
    payload = BytesIO(client.sent[0].write()[4:])
    return raw.functions.messages.EditMessage.read(payload).reply_markup


@pytest.mark.asyncio
async def test_not_passing_a_reply_markup_leaves_the_field_out_of_the_request():
    client = FakeClient()
    await pyrogram.Client.edit_message_reply_markup(client, chat_id=7, message_id=11)
    assert _reply_markup_on_the_wire(client) is None


@pytest.mark.asyncio
async def test_passing_none_leaves_the_field_out_of_the_request():
    client = FakeClient()
    await pyrogram.Client.edit_message_reply_markup(client, chat_id=7, message_id=11, reply_markup=None)
    assert _reply_markup_on_the_wire(client) is None


@pytest.mark.asyncio
async def test_passing_a_markup_sends_its_buttons():
    client = FakeClient()
    await pyrogram.Client.edit_message_reply_markup(
        client,
        chat_id=7,
        message_id=11,
        reply_markup=types.InlineKeyboardMarkup(
            [[types.InlineKeyboardButton("New button", callback_data="new_data")]]
        ),
    )
    sent = _reply_markup_on_the_wire(client)
    assert isinstance(sent, raw.types.ReplyInlineMarkup)
    assert [button.text for row in sent.rows for button in row.buttons] == ["New button"]


class NewClientMethodsFakeClient:
    def __init__(self, answers=None):
        self.sent = []
        self.answers = list(answers or [])

    async def invoke(self, query, *args, **kwargs):
        self.sent.append(query)

        if self.answers:
            return self.answers.pop(0)

        return None

    async def resolve_peer(self, peer_id):
        return raw.types.InputPeerUser(user_id=peer_id, access_hash=0)

    def rnd_id(self):
        return 1


def posts(count=None, messages=()):
    if count is None:
        return raw.types.messages.Messages(
            messages=list(messages), chats=[], users=[], topics=[]
        )

    return raw.types.messages.MessagesSlice(
        count=count, messages=list(messages), chats=[], users=[], topics=[]
    )


@pytest.mark.asyncio
async def test_a_paid_reaction_carries_the_star_count():
    client = NewClientMethodsFakeClient()

    assert await pyrogram.Client.send_paid_reaction(client, 7, 11, 5) is True

    query = client.sent[0]

    assert isinstance(query, raw.functions.messages.SendPaidReaction)
    assert (query.msg_id, query.count) == (11, 5)
    assert query.private is None


@pytest.mark.asyncio
async def test_an_anonymous_paid_reaction_says_so():
    client = NewClientMethodsFakeClient()

    await pyrogram.Client.send_paid_reaction(
        client, 7, 11, 1, privacy=enums.PaidReactionPrivacy.ANONYMOUS
    )

    assert isinstance(client.sent[0].private, raw.types.PaidReactionPrivacyAnonymous)


@pytest.mark.asyncio
async def test_a_paid_reaction_as_a_chat_needs_that_chat():
    client = NewClientMethodsFakeClient()

    with pytest.raises(ValueError):
        await pyrogram.Client.send_paid_reaction(
            client, 7, 11, 1, privacy=enums.PaidReactionPrivacy.CHAT
        )

    await pyrogram.Client.send_paid_reaction(
        client, 7, 11, 1, privacy=enums.PaidReactionPrivacy.CHAT, send_as=99
    )

    assert isinstance(client.sent[0].private, raw.types.PaidReactionPrivacyPeer)


@pytest.mark.asyncio
async def test_searching_posts_counts_without_fetching_them():
    client = NewClientMethodsFakeClient([posts(count=42)])

    assert await pyrogram.Client.search_posts_count(client, "#wzgram") == 42

    query = client.sent[0]

    assert isinstance(query, raw.functions.channels.SearchPosts)
    assert query.hashtag == "wzgram"
    assert query.limit == 1


@pytest.mark.asyncio
async def test_counting_posts_falls_back_to_the_messages_it_got():
    client = NewClientMethodsFakeClient([posts(messages=[])])

    assert await pyrogram.Client.search_posts_count(client, query="wzgram") == 0
    assert client.sent[0].query == "wzgram"


@pytest.mark.asyncio
async def test_a_post_search_needs_something_to_search_for():
    with pytest.raises(ValueError):
        await pyrogram.Client.search_posts_count(NewClientMethodsFakeClient())

    with pytest.raises(ValueError):
        async for _ in pyrogram.Client.search_posts(NewClientMethodsFakeClient()):
            pass


@pytest.mark.asyncio
async def test_a_post_search_stops_at_the_limit(monkeypatch):
    from pyrogram import utils

    made = [
        types.Message(id=i, chat=types.Chat(id=-100, type=enums.ChatType.CHANNEL))
        for i in range(1, 4)
    ]

    async def parse_messages(client, messages, replies=1):
        return made

    monkeypatch.setattr(utils, "parse_messages", parse_messages)

    client = NewClientMethodsFakeClient([posts(messages=made), posts(messages=made)])
    seen = [m async for m in pyrogram.Client.search_posts(client, "wzgram", limit=2)]

    assert [m.id for m in seen] == [1, 2]
    assert len(client.sent) == 1


@pytest.mark.asyncio
async def test_gift_colors_are_sent_as_a_collectible():
    client = NewClientMethodsFakeClient([True])

    assert await pyrogram.Client.set_upgraded_gift_colors(client, 123) is True

    query = client.sent[0]

    assert isinstance(query, raw.functions.account.UpdateColor)
    assert isinstance(query.color, raw.types.InputPeerColorCollectible)
    assert query.color.collectible_id == 123


@pytest.mark.asyncio
async def test_a_live_photo_sends_the_media_the_type_built(monkeypatch):
    built = raw.types.InputMediaEmpty()

    async def write(self, **kwargs):
        return built

    monkeypatch.setattr(types.InputMediaLivePhoto, "write", write)

    from pyrogram import utils

    async def parse_text_entities(client, text, parse_mode, entities):
        return {"message": text, "entities": None}

    monkeypatch.setattr(utils, "parse_text_entities", parse_text_entities)

    async def get_reply_to(*args, **kwargs):
        return None

    monkeypatch.setattr(utils, "get_reply_to", get_reply_to)

    client = NewClientMethodsFakeClient([raw.types.Updates(updates=[], users=[], chats=[], date=0, seq=0)])

    await pyrogram.Client.send_live_photo(client, 7, "clip.mp4", "still.jpg", caption="hi")

    query = client.sent[0]

    assert isinstance(query, raw.functions.messages.SendMedia)
    assert query.media is built
    assert query.message == "hi"


class _Recorder:
    def __init__(self, result=True):
        self.calls = []
        self.result = result

    async def invoke(self, query, *args, **kwargs):
        self.calls.append(query)
        return self.result


async def test_reorder_folders_inserts_the_main_list_and_leaves_the_argument_alone():
    from pyrogram.methods.chats.reorder_folders import ReorderFolders

    class _Client(_Recorder, ReorderFolders):
        pass

    client = _Client()
    folder_ids = [2, 5, 4]

    await client.reorder_folders(folder_ids, main_chat_list_position=1)

    assert client.calls[0].order == [2, 0, 5, 4]
    assert folder_ids == [2, 5, 4]


async def test_reorder_folders_keeps_the_order_when_the_main_list_is_first():
    from pyrogram.methods.chats.reorder_folders import ReorderFolders

    class _Client(_Recorder, ReorderFolders):
        pass

    client = _Client()

    await client.reorder_folders([2, 5])

    assert client.calls[0].order == [2, 5]


async def test_toggle_folder_tags_passes_the_flag_through():
    from pyrogram.methods.chats.toggle_folder_tags import ToggleFolderTags

    class _Client(_Recorder, ToggleFolderTags):
        pass

    client = _Client()

    await client.toggle_folder_tags(False)

    assert client.calls[0].enabled is False


async def test_set_chat_member_tag_clears_the_tag_with_an_empty_rank():
    from pyrogram.methods.chats.set_chat_member_tag import SetChatMemberTag

    class _Client(_Recorder, SetChatMemberTag):
        async def resolve_peer(self, peer_id):
            return raw.types.InputPeerUser(user_id=1, access_hash=0)

    client = _Client()

    assert await client.set_chat_member_tag(-5, 1) is True
    assert client.calls[0].rank == ""


async def test_set_chat_discussion_group_needs_at_least_one_chat():
    from pyrogram.methods.chats.set_chat_discussion_group import SetChatDiscussionGroup

    class _Client(_Recorder, SetChatDiscussionGroup):
        async def resolve_peer(self, peer_id):
            raise AssertionError("must not resolve anything")

    with pytest.raises(ValueError):
        await _Client().set_chat_discussion_group()


async def test_set_chat_discussion_group_unlinks_with_an_empty_channel():
    from pyrogram.methods.chats.set_chat_discussion_group import SetChatDiscussionGroup

    class _Client(_Recorder, SetChatDiscussionGroup):
        async def resolve_peer(self, peer_id):
            return raw.types.InputPeerChannel(channel_id=7, access_hash=0)

    client = _Client()

    await client.set_chat_discussion_group(chat_id="@channel")

    assert isinstance(client.calls[0].broadcast, raw.types.InputPeerChannel)
    assert isinstance(client.calls[0].group, raw.types.InputChannelEmpty)


async def test_set_chat_discussion_group_rejects_a_user():
    from pyrogram.methods.chats.set_chat_discussion_group import SetChatDiscussionGroup

    class _Client(_Recorder, SetChatDiscussionGroup):
        async def resolve_peer(self, peer_id):
            return raw.types.InputPeerUser(user_id=1, access_hash=0)

    with pytest.raises(ValueError):
        await _Client().set_chat_discussion_group("@user", "@group")


async def test_set_chat_direct_messages_group_sends_the_star_price():
    from pyrogram.methods.chats.set_chat_direct_messages_group import SetChatDirectMessagesGroup

    class _Client(_Recorder, SetChatDirectMessagesGroup):
        async def resolve_peer(self, peer_id):
            return raw.types.InputPeerChannel(channel_id=7, access_hash=0)

    client = _Client()

    await client.set_chat_direct_messages_group(-100, 25, is_enabled=True)

    assert client.calls[0].send_paid_messages_stars == 25
    assert client.calls[0].broadcast_messages_allowed is True


async def test_set_main_profile_tab_splits_account_from_channel():
    from pyrogram.methods.chats.set_main_profile_tab import SetMainProfileTab

    class _Me(_Recorder, SetMainProfileTab):
        async def resolve_peer(self, peer_id):
            return raw.types.InputPeerSelf()

    class _Channel(_Recorder, SetMainProfileTab):
        async def resolve_peer(self, peer_id):
            return raw.types.InputPeerChannel(channel_id=7, access_hash=0)

    me = _Me()
    channel = _Channel()

    await me.set_main_profile_tab("me", enums.ProfileTab.GIFTS)
    await channel.set_main_profile_tab("@channel", enums.ProfileTab.GIFTS)

    assert isinstance(me.calls[0], raw.functions.account.SetMainProfileTab)
    assert isinstance(me.calls[0].tab, raw.types.ProfileTabGifts)
    assert isinstance(channel.calls[0], raw.functions.channels.SetMainProfileTab)


async def test_set_chat_accent_color_uses_the_account_request_for_yourself():
    from pyrogram.methods.chats.set_chat_accent_color import SetChatAccentColor

    class _Client(_Recorder, SetChatAccentColor):
        async def resolve_peer(self, peer_id):
            return raw.types.InputPeerSelf()

    client = _Client()

    await client.set_chat_accent_color("me", 5, for_profile=True)

    assert isinstance(client.calls[0], raw.functions.account.UpdateColor)
    assert client.calls[0].color.color == 5
    assert client.calls[0].for_profile is True


async def test_set_chat_accent_color_clears_the_color_when_nothing_is_given():
    from pyrogram.methods.chats.set_chat_accent_color import SetChatAccentColor

    class _Client(_Recorder, SetChatAccentColor):
        async def resolve_peer(self, peer_id):
            return raw.types.InputPeerSelf()

    client = _Client()

    await client.set_chat_accent_color("me")

    assert client.calls[0].color is None


async def test_set_chat_accent_color_uses_the_channel_request_for_a_channel():
    from pyrogram.methods.chats.set_chat_accent_color import SetChatAccentColor

    class _Client(_Recorder, SetChatAccentColor):
        async def resolve_peer(self, peer_id):
            return raw.types.InputPeerChannel(channel_id=7, access_hash=0)

    client = _Client(raw.types.Updates(updates=[], users=[], chats=[], date=0, seq=0))

    await client.set_chat_accent_color("@channel", 5)

    assert isinstance(client.calls[0], raw.functions.channels.UpdateColor)
    assert client.calls[0].color == 5


async def test_set_chat_accent_color_rejects_another_user():
    from pyrogram.methods.chats.set_chat_accent_color import SetChatAccentColor

    class _Client(_Recorder, SetChatAccentColor):
        async def resolve_peer(self, peer_id):
            return raw.types.InputPeerUser(user_id=1, access_hash=0)

    with pytest.raises(ValueError):
        await _Client().set_chat_accent_color("@user", 5)


async def test_transfer_chat_ownership_rejects_a_chat_that_is_not_a_channel():
    from pyrogram.methods.chats.transfer_chat_ownership import TransferChatOwnership

    class _Client(_Recorder, TransferChatOwnership):
        async def resolve_peer(self, peer_id):
            return raw.types.InputPeerChat(chat_id=5)

    with pytest.raises(ValueError):
        await _Client().transfer_chat_ownership(-5, 1, "password")


async def test_transfer_chat_ownership_accepts_your_own_account_as_the_new_owner():
    from pyrogram.methods.chats.transfer_chat_ownership import TransferChatOwnership

    class _Client(_Recorder, TransferChatOwnership):
        async def resolve_peer(self, peer_id):
            if peer_id == "me":
                return raw.types.InputPeerSelf()
            return raw.types.InputPeerChannel(channel_id=7, access_hash=0)

        async def invoke(self, query, *args, **kwargs):
            self.calls.append(query)

            if isinstance(query, raw.functions.account.GetPassword):
                raise RuntimeError("reached the password step")

            return True

    with pytest.raises(RuntimeError, match="reached the password step"):
        await _Client().transfer_chat_ownership(-100, "me", "password")


async def test_transfer_chat_ownership_rejects_a_new_owner_that_is_not_a_user():
    from pyrogram.methods.chats.transfer_chat_ownership import TransferChatOwnership

    class _Client(_Recorder, TransferChatOwnership):
        async def resolve_peer(self, peer_id):
            return raw.types.InputPeerChannel(channel_id=7, access_hash=0)

    with pytest.raises(ValueError):
        await _Client().transfer_chat_ownership(-100, "@channel", "password")


class StartBotAndBotPhotoFakeClient:
    def __init__(self, result=True):
        self.sent = None
        self.result = result
        self.messages = []
        self.saved = []
        self.me = Mock(id=999, is_bot=False, is_premium=False)
        self.message_cache = {}
        self.parse_mode = None

    async def invoke(self, query, **kwargs):
        self.sent = query
        return self.result

    async def resolve_peer(self, chat_id):
        return raw.types.InputPeerUser(user_id=777, access_hash=42)

    async def save_file(self, path, *args, **kwargs):
        if path is None:
            return None

        self.saved.append(path)
        return raw.types.InputFile(id=1, parts=1, name=str(path), md5_checksum="")

    async def send_message(self, chat_id, text, *args, **kwargs):
        self.messages.append((chat_id, text))
        return "sent"

    def rnd_id(self):
        return 12345

    async def start_bot(self, chat_id, param=""):
        return await pyrogram.Client.start_bot(self, chat_id, param)

    async def set_bot_profile_photo(self, bot_user_id, **kwargs):
        return await pyrogram.Client.set_bot_profile_photo(self, bot_user_id, **kwargs)


@pytest.fixture
def client():
    return StartBotAndBotPhotoFakeClient()


def bot_user():
    return raw.types.User(
        id=777, first_name="Bot", bot=True, usernames=[], restriction_reason=[],
        access_hash=42
    )


def updates(*update_list):
    return raw.types.Updates(
        updates=list(update_list), users=[bot_user()], chats=[], date=0, seq=0
    )


def raw_message(message_id=55):
    return raw.types.Message(
        id=message_id,
        peer_id=raw.types.PeerUser(user_id=777),
        from_id=raw.types.PeerUser(user_id=777),
        date=1700000000,
        restriction_reason=[],
        message="hi",
        entities=[],
    )


async def test_start_bot_without_a_param_sends_the_plain_command(client):
    assert await client.start_bot("wzgrambot") == "sent"
    assert client.messages == [("wzgrambot", "/start")]
    assert client.sent is None


async def test_start_bot_with_a_param_invokes_start_bot(client):
    client.result = updates()

    await client.start_bot("wzgrambot", "ref123456")

    assert isinstance(client.sent, raw.functions.messages.StartBot)
    assert client.sent.start_param == "ref123456"
    assert client.sent.random_id == 12345
    assert client.sent.bot == client.sent.peer
    assert client.sent.bot.user_id == 777
    assert not client.messages


async def test_start_bot_returns_the_message_the_server_sent(client):
    client.result = updates(
        raw.types.UpdateNewMessage(message=raw_message(), pts=1, pts_count=1)
    )

    message = await client.start_bot("wzgrambot", "ref123456")

    assert isinstance(message, types.Message)
    assert message.id == 55


async def test_start_bot_returns_none_when_no_message_arrives(client):
    client.result = updates(
        raw.types.UpdateMessageID(id=1, random_id=12345)
    )

    assert await client.start_bot("wzgrambot", "ref123456") is None


async def test_set_bot_profile_photo_uploads_a_photo_for_that_bot(client):
    assert await client.set_bot_profile_photo("wzgrambot", photo="new.jpg") is True

    assert isinstance(client.sent, raw.functions.photos.UploadProfilePhoto)
    assert client.sent.bot.user_id == 777
    assert client.sent.file is not None
    assert client.sent.video is None
    assert client.saved == ["new.jpg"]


async def test_set_bot_profile_photo_uploads_a_video_for_that_bot(client):
    assert await client.set_bot_profile_photo("wzgrambot", video="new.mp4") is True

    assert isinstance(client.sent, raw.functions.photos.UploadProfilePhoto)
    assert client.sent.file is None
    assert client.sent.video is not None
    assert client.saved == ["new.mp4"]


async def test_set_bot_profile_photo_with_neither_removes_the_photo(client):
    assert await client.set_bot_profile_photo("wzgrambot") is True

    assert isinstance(client.sent, raw.functions.photos.UpdateProfilePhoto)
    assert isinstance(client.sent.id, raw.types.InputPhotoEmpty)
    assert client.sent.bot.user_id == 777
    assert client.saved == []


async def test_removing_a_bot_photo_never_uploads_anything(client):
    await client.set_bot_profile_photo("wzgrambot")

    assert not hasattr(client.sent, "file")


class InvoiceAndForumFakeClient:
    test_mode = False

    def __init__(self):
        self.sent = None

    async def invoke(self, query, **kwargs):
        self.sent = query
        return True

    async def resolve_peer(self, chat_id):
        return raw.types.InputPeerChannel(channel_id=chat_id, access_hash=0)

    async def pin_forum_topic(self, chat_id, topic_id):
        return await pyrogram.Client.pin_forum_topic(self, chat_id, topic_id)

    async def unpin_forum_topic(self, chat_id, topic_id):
        return await pyrogram.Client.unpin_forum_topic(self, chat_id, topic_id)


@pytest.fixture
def client_invoice_and_forum():
    return InvoiceAndForumFakeClient()


def invoice_content(**kwargs):
    return types.InputInvoiceMessageContent(
        title="t", description="d", payload="p", currency="XTR",
        prices=[types.LabeledPrice("one star", 7)], **kwargs
    )


async def test_an_invoice_photo_without_sizes_still_serialises():
    content = invoice_content(photo_url="https://example.org/a.jpg")

    written = await content.write(InvoiceAndForumFakeClient(), None)

    assert bytes(written.write())
    assert written.photo.size == 0
    assert written.photo.attributes[0].w == 0
    assert written.photo.attributes[0].h == 0


async def test_given_photo_sizes_are_kept():
    content = invoice_content(
        photo_url="https://example.org/a.jpg", photo_size=1024,
        photo_width=64, photo_height=48)

    written = await content.write(InvoiceAndForumFakeClient(), None)

    assert written.photo.size == 1024
    assert written.photo.attributes[0].w == 64
    assert written.photo.attributes[0].h == 48


def test_a_total_amount_is_derived_from_the_prices():
    raw_invoice = raw.types.Invoice(
        currency="XTR",
        prices=[raw.types.LabeledPrice(label="a", amount=7),
                raw.types.LabeledPrice(label="b", amount=3)],
    )

    invoice = types.Invoice._parse(None, raw_invoice)

    assert invoice.total_amount == 10
    assert [price.amount for price in invoice.prices] == [7, 3]


def test_a_reported_total_amount_wins():
    raw_invoice = raw.types.MessageMediaInvoice(
        title="t", description="d", currency="XTR", total_amount=99, start_param="")

    invoice = types.Invoice._parse(None, raw_invoice)

    assert invoice.total_amount == 99


async def test_pinning_a_topic_asks_the_server_to_pin(client_invoice_and_forum):
    assert await client_invoice_and_forum.pin_forum_topic(-100123, 7) is True
    assert isinstance(client_invoice_and_forum.sent, raw.functions.messages.UpdatePinnedForumTopic)
    assert client_invoice_and_forum.sent.topic_id == 7
    assert client_invoice_and_forum.sent.pinned is True


async def test_unpinning_a_topic_asks_the_server_to_unpin(client_invoice_and_forum):
    assert await client_invoice_and_forum.unpin_forum_topic(-100123, 7) is True
    assert client_invoice_and_forum.sent.pinned is False


def raw_set(set_id, name="set"):
    return raw.types.StickerSet(
        id=set_id,
        access_hash=1,
        title=name,
        short_name=name,
        count=0,
        hash=0,
    )


class OwnedClient:
    def __init__(self, pages):
        self.pages = pages
        self.sent = []

    async def invoke(self, query):
        self.sent.append(query)
        page = self.pages[min(len(self.sent), len(self.pages)) - 1]

        return raw.types.messages.MyStickers(
            count=page[0],
            sets=[raw.types.StickerSetNoCovered(set=raw_set(i, f"s{i}")) for i in page[1]],
        )


async def owned(client, **kwargs):
    return [s.id async for s in pyrogram.Client.get_owned_sticker_sets(client, **kwargs)]


@pytest.mark.asyncio
async def test_owned_sets_stop_when_telegram_repeats_the_page():
    client = OwnedClient([(250, list(range(100)))])

    assert await owned(client) == list(range(100))
    assert len(client.sent) == 2


@pytest.mark.asyncio
async def test_owned_sets_page_forward_and_stop_at_the_count():
    client = OwnedClient([(3, [1, 2]), (3, [2, 3]), (3, [3])])

    assert await owned(client, limit=0) == [1, 2]

    client = OwnedClient([(250, list(range(100))), (250, list(range(100, 200))), (250, list(range(200, 250)))])

    assert await owned(client) == list(range(250))
    assert len(client.sent) == 3


@pytest.mark.asyncio
async def test_a_set_without_stickers_parses():
    sticker_set = await types.StickerSet._parse(
        None,
        raw.types.messages.StickerSet(set=raw_set(9, "empty"), packs=[], keywords=[], documents=[]),
    )

    assert sticker_set.stickers == []
    assert sticker_set.thumbs is None
    assert sticker_set.link == "https://t.me/addstickers/empty"


def test_mask_position_writes_back_what_it_read():
    coords = raw.types.MaskCoords(n=2, x=0.5, y=-1.0, zoom=2.0)
    written = types.MaskPosition._parse(coords).write()

    assert (written.n, written.x, written.y, written.zoom) == (2, 0.5, -1.0, 2.0)


def test_urls_and_files_are_uploaded_and_anything_else_is_a_file_id(tmp_path):
    local = tmp_path / "s.png"
    local.write_bytes(b"x")

    def sticker(value):
        return types.InputSticker(value, enums.StickerFormat.STATIC, ["👍"])

    assert sticker("https://example.com/s.png")._is_upload()
    assert sticker(str(local))._is_upload()
    assert sticker(io.BytesIO(b"x"))._is_upload()
    assert not sticker("CAACAgQAAx")._is_upload()
    assert not sticker("ftp://example.com/s.png")._is_url()


def test_a_download_over_the_cap_is_refused(monkeypatch):
    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

    monkeypatch.setattr(input_sticker, "MAX_DOWNLOAD_SIZE", 4)
    monkeypatch.setattr(input_sticker.urllib.request, "urlopen", lambda *a, **k: Response(b"12345"))

    with pytest.raises(ValueError):
        types.InputSticker._download("https://example.com/s.png")

    monkeypatch.setattr(input_sticker.urllib.request, "urlopen", lambda *a, **k: Response(b"1234"))

    assert types.InputSticker._download("https://example.com/s.png") == b"1234"


class FakeSession:
    MAX_RETRIES = 10
    auth_key_rejected = False

    def __init__(self, *args, **kwargs):
        self.auth_key = args[2]
        self.is_media = kwargs.get("is_media", False)
        self.is_started = asyncio.Event()
        self.stopped = False

    async def start(self, *args, **kwargs):
        self.is_started.set()

    async def stop(self):
        self.stopped = True
        self.is_started.clear()

    async def invoke(self, *args, **kwargs):
        return None


class FakeAuth:
    def __init__(self, *args, **kwargs):
        pass

    async def create(self):
        return b"fresh-key"


class TerminateSessionsFakeClient(Terminate):
    get_session = pyrogram.Client.get_session

    def __init__(self):
        self.is_initialized = True
        self.takeout_id = None
        self.ipv6 = False
        self.crypto_executor = None
        self.rate_limiter = None
        self.executor = None
        self.business_connections = {}
        self.sessions = {}
        self.media_sessions = {}
        self.media_session_pools = {}
        self._session_locks = {}
        self._media_sessions_locks = {}
        self._session_creation_gate = asyncio.Semaphore(4)
        self.updates_watchdog_event = asyncio.Event()
        self.updates_watchdog_task = None
        self.media_pool_reaper_event = asyncio.Event()
        self.media_pool_reaper_task = None
        self.listeners = ListenerRegistry(self)
        self.dispatcher = SimpleNamespace(stop=self._noop)
        self.session = FakeSession(self, 1, b"home-key", False)

        class Storage:
            async def save(self):
                pass

            async def test_mode(self):
                return False

            async def dc_id(self):
                return 1

            async def auth_key(self):
                return b"home-key"

        self.storage = Storage()

    async def _noop(self):
        pass

    async def get_dc_option(self, dc_id=None, is_media=False, is_cdn=False, ipv6=False):
        return SimpleNamespace(ip_address=f"10.0.0.{dc_id}", port=443)

    async def invoke(self, query, *args, **kwargs):
        await asyncio.sleep(0)
        return SimpleNamespace(id=1, bytes=b"exported")


@pytest.fixture(autouse=True)
def _stub_session(monkeypatch):
    monkeypatch.setattr(pyrogram.client, "Session", FakeSession)
    monkeypatch.setattr(pyrogram.client, "Auth", FakeAuth)


async def test_a_media_session_caches_a_non_media_session_too():
    client = TerminateSessionsFakeClient()
    await client.get_session(4, is_media=True)

    assert list(client.media_sessions) == [4]
    assert list(client.sessions) == [4]


async def test_terminate_stops_every_cached_session():
    client = TerminateSessionsFakeClient()
    await client.get_session(4, is_media=True)
    client.media_session_pools[4] = [FakeSession(client, 4, b"pool-key", False, is_media=True)]

    cached = [
        *client.sessions.values(),
        *client.media_sessions.values(),
        *(s for pool in client.media_session_pools.values() for s in pool),
    ]
    assert len(cached) == 3

    await client.terminate()

    assert all(s.stopped for s in cached)
    assert not client.sessions
    assert not client.media_sessions
    assert not client.media_session_pools


async def test_stopping_a_cached_session_does_not_fire_the_disconnect_handler():
    fired = []

    async def on_disconnect(client):
        fired.append(client)

    client = SimpleNamespace(
        session=None, disconnect_handler=on_disconnect, ipv6=False, proxy=None
    )

    main = Session(client, 1, b"k" * 256, False)
    client.session = main
    cached = Session(client, 4, b"k" * 256, False)

    await cached.stop()
    assert fired == []

    await main.stop()
    assert fired == [client]


class StoppingClient(Stop):
    """A client that connected but never finished starting up.

    A bad session string leaves exactly this state: connect() succeeded, start()
    raised before initialize(), and the caller still has to stop it.
    """

    def __init__(self, is_initialized, is_connected):
        self.is_initialized = is_initialized
        self.is_connected = is_connected
        self.terminated = False
        self.disconnected = False
        self.loop = asyncio.get_event_loop()

    async def terminate(self, clear_handlers: bool = True):
        if not self.is_initialized:
            raise ConnectionError("Client is already terminated")

        self.terminated = True
        self.is_initialized = False

    async def disconnect(self):
        if not self.is_connected:
            raise ConnectionError("Client is already disconnected")

        if self.is_initialized:
            raise ConnectionError("Can not disconnect an initialized client")

        self.disconnected = True
        self.is_connected = False


async def test_stopping_a_half_started_client_still_disconnects_it(caplog):
    client = StoppingClient(is_initialized=False, is_connected=True)

    with caplog.at_level(logging.ERROR):
        await client.stop()

    assert client.disconnected, (
        "terminate raising ConnectionError used to abandon the socket, because "
        "both calls shared one try block"
    )
    assert not caplog.records, (
        "a client that never finished starting up is not an error to report"
    )


async def test_stopping_a_started_client_does_both():
    client = StoppingClient(is_initialized=True, is_connected=True)

    await client.stop()

    assert client.terminated and client.disconnected


async def test_stopping_an_already_stopped_client_is_quiet(caplog):
    client = StoppingClient(is_initialized=False, is_connected=False)

    with caplog.at_level(logging.ERROR):
        await client.stop()

    assert not caplog.records
    assert not client.terminated and not client.disconnected


class HistoryServer:
    """A messages.GetHistory that answers the way Telegram does."""

    def __init__(self, ids):
        self.ids = sorted(ids, reverse=True)
        self.requests = 0

    async def invoke(self, query, *args, **kwargs):
        self.requests += 1

        if self.requests > 50:
            raise AssertionError("get_chat_history is not making progress")

        ordered = self.ids

        if query.offset_id:
            cursor = next(
                (i for i, id in enumerate(ordered) if id < query.offset_id),
                len(ordered)
            )
        else:
            cursor = 0

        start = max(0, cursor + query.add_offset)
        window = ordered[start:start + query.limit]

        return [
            id for id in window
            if id > query.min_id and (not query.max_id or id < query.max_id)
        ]

    async def resolve_peer(self, peer_id):
        return raw.types.InputPeerUser(user_id=1, access_hash=0)


@pytest.fixture
def parsed(monkeypatch):
    async def parse_messages(client, messages, replies=1):
        return [types.Message(id=id) for id in messages]

    monkeypatch.setattr(utils, "parse_messages", parse_messages)


@pytest.mark.asyncio
async def test_a_reversed_history_walks_forward_and_stops(parsed):
    server = HistoryServer(range(1, 11))

    seen = [m.id async for m in pyrogram.Client.get_chat_history(server, 7, reverse=True)]

    assert seen == list(range(1, 11))


@pytest.mark.asyncio
async def test_a_plain_history_still_walks_back_and_stops(parsed):
    server = HistoryServer(range(1, 11))

    seen = [m.id async for m in pyrogram.Client.get_chat_history(server, 7)]

    assert seen == list(range(10, 0, -1))


@pytest.mark.asyncio
async def test_a_reversed_history_crosses_page_boundaries(parsed):
    server = HistoryServer(range(1, 251))

    seen = [m.id async for m in pyrogram.Client.get_chat_history(server, 7, reverse=True)]

    assert seen == list(range(1, 251))
    assert server.requests > 2


@pytest.mark.asyncio
async def test_the_boundaries_are_inclusive_both_ways(parsed):
    forward = [
        m.id async for m in pyrogram.Client.get_chat_history(
            HistoryServer(range(1, 11)), 7, min_id=4, max_id=7, reverse=True
        )
    ]

    backward = [
        m.id async for m in pyrogram.Client.get_chat_history(
            HistoryServer(range(1, 11)), 7, min_id=4, max_id=7
        )
    ]

    assert forward == [4, 5, 6, 7]
    assert backward == [7, 6, 5, 4]


@pytest.mark.asyncio
async def test_a_limit_cuts_a_reversed_walk_short(parsed):
    server = HistoryServer(range(1, 11))

    seen = [
        m.id async for m in pyrogram.Client.get_chat_history(
            server, 7, limit=4, reverse=True
        )
    ]

    assert seen == [1, 2, 3, 4]


# Every one of these forwards the raw result untouched.
PASSTHROUGH = [
    ("can_bot_send_message", {"bot": 1}),
    ("create_business_chat_link", {"link": None}),
    ("delete_business_chat_link", {"slug": "s"}),
    ("update_business_away_message", {"message": None}),
    ("update_business_greeting_message", {"message": None}),
    ("update_business_intro", {"intro": None}),
    ("update_business_location", {"address": "a"}),
    ("update_business_work_hours", {"business_work_hours": None}),
    ("get_bot_info", {"bot": 1}),
    ("resolve_business_chat_link", {"slug": "s"}),
]


@pytest.fixture
def app():
    client = pyrogram.Client("returns", api_id=1, api_hash="x", in_memory=True)

    async def resolve_peer(*args, **kwargs):
        return raw.types.InputPeerSelf()

    client.resolve_peer = resolve_peer
    return client


@pytest.mark.parametrize("name,kwargs", PASSTHROUGH)
async def test_the_raw_result_reaches_the_caller(app, name, kwargs):
    sentinel = object()

    async def invoke(*args, **kwargs):
        return sentinel

    app.invoke = invoke

    assert await getattr(app, name)(**kwargs) is sentinel


async def test_retracting_a_vote_returns_a_poll_not_a_coroutine(app):
    poll = raw.types.Poll(
        id=1,
        hash=0,
        question=raw.types.TextWithEntities(text="q", entities=[]),
        answers=[
            raw.types.PollAnswer(
                text=raw.types.TextWithEntities(text="a", entities=[]), option=b"1"
            )
        ],
    )

    async def invoke(*args, **kwargs):
        return raw.types.Updates(
            updates=[
                raw.types.UpdateMessagePoll(
                    poll_id=1,
                    poll=poll,
                    results=raw.types.PollResults(results=[], total_voters=0),
                )
            ],
            users=[],
            chats=[],
            date=0,
            seq=0,
        )

    app.invoke = invoke

    result = await app.retract_vote(1, 2)

    assert not inspect.iscoroutine(result)
    assert isinstance(result, pyrogram.types.Poll)


async def test_closing_before_a_connection_exists_opens_no_socket_to_leak():
    protocol = TCP(False, None)

    assert protocol.socket is None
    assert protocol.writer is None

    await protocol.close()

    assert protocol.socket is None
    assert protocol.is_connected is False


@pytest.mark.parametrize("kwargs", [{"message_ids": 0}, {"reply_to_message_ids": 0}])
async def test_get_messages_sends_message_id_zero(kwargs):
    from unittest.mock import AsyncMock, MagicMock

    from pyrogram.methods.messages.get_messages import GetMessages

    client = MagicMock()
    client.resolve_peer = AsyncMock(return_value=raw.types.InputPeerSelf())
    client.invoke = AsyncMock(return_value=raw.types.messages.Messages(messages=[], chats=[], users=[], topics=[]))

    assert await GetMessages.get_messages(client, "me", **kwargs) is None
    assert client.invoke.await_args.args[0].id[0].id == 0


def _wallet_addresses(*user_ids):
    return raw.types.wallet.UserAddresses(
        addresses=[
            raw.types.WalletUserAddress(user_id=i, address=f"UQ{i}", public_key=bytes([i]))
            for i in user_ids
        ],
        users=[raw.types.User(id=i, first_name=str(i), usernames=[], restriction_reason=[]) for i in user_ids]
    )


async def test_wallet_addresses_are_asked_for_by_user():
    client = FakeClient([_wallet_addresses(5, 6)])

    found = await pyrogram.Client.get_user_ton_wallet_addresses(client, [5, 6])

    sent = client.sent[0]
    assert isinstance(sent, raw.functions.wallet.GetUserAddresses)
    assert [p.user_id for p in sent.id] == [5, 6] and sent.addresses == [] and not sent.force
    assert [(a.wallet_address, a.user.id) for a in found] == [("UQ5", 5), ("UQ6", 6)]


async def test_a_single_wallet_user_is_accepted_too():
    client = FakeClient([_wallet_addresses(5)])

    found = await pyrogram.Client.get_user_ton_wallet_addresses(client, 5)

    assert [a.user.id for a in found] == [5]


async def test_creating_a_user_wallet_forces_the_lookup():
    client = FakeClient([_wallet_addresses(5)])

    created = await pyrogram.Client.create_user_wallet(client, 5)

    assert client.sent[0].force is True
    assert created.wallet_address == "UQ5"


async def test_a_wallet_is_looked_up_by_its_address():
    client = FakeClient([_wallet_addresses(5), _wallet_addresses()])

    found = await pyrogram.Client.get_address_ton_wallet(client, "UQ5")
    missing = await pyrogram.Client.get_address_ton_wallet(client, "UQnone")

    assert client.sent[0].addresses == ["UQ5"] and client.sent[0].id == []
    assert found.wallet_address == "UQ5" and found.user.id == 5
    assert missing is None


async def test_the_proof_challenge_keeps_its_expiry():
    client = FakeClient([raw.types.wallet.ProofChallenge(payload="p", expires=1700000000, domain="d")])

    challenge = await pyrogram.Client.get_ton_wallet_ownership_proof_challenge(client)

    assert (challenge.payload, challenge.domain) == ("p", "d")
    assert challenge.expiration_date.timestamp() == 1700000000


async def test_replacing_a_wallet_sends_the_proof_without_a_password():
    state = raw.types.WalletState(address="UQ1", public_key=b"k", balance=7, backup_enabled=True)
    client = FakeClient([state])
    proof = types.TonWalletOwnershipProof(public_key=b"new", timestamp=10, signature=b"sig")

    result = await pyrogram.Client.replace_ton_wallet(client, proof)

    sent = client.sent[0]
    assert isinstance(sent.wallet, raw.types.InputWalletImported)
    assert (sent.wallet.public_key, sent.wallet.proof.timestamp, sent.wallet.proof.signature) == (b"new", 10, b"sig")
    assert sent.password is None
    assert (result.wallet_address, result.gram_amount, result.is_backup_enabled) == ("UQ1", 7, True)


async def test_deleting_a_wallet_asks_for_a_new_one():
    client = FakeClient([raw.types.WalletStateEmpty(creating=True)])

    result = await pyrogram.Client.delete_ton_wallet(client)

    assert isinstance(client.sent[0].wallet, raw.types.InputWalletNew)
    assert result.is_being_created is True and result.wallet_address is None


async def test_deleting_a_gift_sends_the_saved_gift():
    client = FakeClient([True])
    client.SAVED_GIFT_RE = pyrogram.Client.SAVED_GIFT_RE
    client.UPGRADED_GIFT_RE = pyrogram.Client.UPGRADED_GIFT_RE

    assert await pyrogram.Client.delete_gift(client, "https://t.me/nft/abc-1") is True
    assert isinstance(client.sent[0], raw.functions.payments.DeleteStarGift)
    assert client.sent[0].stargift.slug == "abc-1"


async def test_the_ton_wallet_state_is_read():
    client = FakeClient([raw.types.WalletState(
        address="UQme", public_key=b"k", balance=7, backup_enabled=True, can_export_phrase=True
    )])

    state = await pyrogram.Client.get_ton_wallet_state(client)

    assert isinstance(client.sent[0], raw.functions.wallet.GetState)
    assert (state.wallet_address, state.gram_amount, state.is_backup_enabled) == ("UQme", 7, True)


async def test_a_wallet_state_update_reaches_the_wallet_handler():
    from unittest.mock import Mock

    from pyrogram.dispatcher import Dispatcher
    from pyrogram.handlers import TonWalletStateHandler

    parser = Dispatcher(Mock(listeners=None)).update_parsers[raw.types.UpdateWalletState]

    state, handler_type = await parser(
        raw.types.UpdateWalletState(state=raw.types.WalletStateEmpty(creating=True)), {}, {}
    )

    assert handler_type is TonWalletStateHandler
    assert state.is_being_created is True and state.wallet_address is None


def _backdrop(i):
    return raw.types.ShareThemeBackdropOption(
        backdrop_id=i, name=f"b{i}", center_color=1, edge_color=2, pattern_color=3, text_color=4
    )


async def test_share_theme_backdrops_are_listed():
    client = FakeClient([raw.types.ShareThemeBackdrops(hash=1, backdrops=[_backdrop(0), _backdrop(49)])])

    found = await pyrogram.Client.get_share_theme_backdrops(client)

    assert client.sent[0].hash == 0
    assert [(b.id, b.name, b.text_color) for b in found] == [(0, "b0", 4), (49, "b49", 4)]


async def test_unchanged_share_theme_backdrops_are_an_empty_list():
    client = FakeClient([raw.types.ShareThemeBackdropsNotModified()])

    assert await pyrogram.Client.get_share_theme_backdrops(client) == []


async def test_a_share_theme_is_set_from_a_backdrop_and_emojis():
    client = FakeClient([True])

    assert await pyrogram.Client.set_share_theme(client, backdrop_id=49, emojis=["🔥", 7], chat_id=-100) is True

    sent = client.sent[0]
    assert isinstance(sent.peer, raw.types.InputPeerChannel) and sent.theme.backdrop_id == 49
    assert [type(e) for e in sent.theme.emojis] == [raw.types.ReactionEmoji, raw.types.ReactionCustomEmoji]
    assert (sent.theme.emojis[0].emoticon, sent.theme.emojis[1].document_id) == ("🔥", 7)


async def test_no_share_theme_arguments_mean_the_default_theme():
    client = FakeClient([True])

    await pyrogram.Client.set_share_theme(client)

    assert isinstance(client.sent[0].theme, raw.types.ShareThemeDefault)


async def test_a_share_theme_from_a_gift_uses_the_owned_gift():
    client = FakeClient([True])
    client.SAVED_GIFT_RE = pyrogram.Client.SAVED_GIFT_RE
    client.UPGRADED_GIFT_RE = pyrogram.Client.UPGRADED_GIFT_RE

    await pyrogram.Client.set_share_theme(client, gift_id="123456")

    assert client.sent[0].theme.stargift == raw.types.InputSavedStarGiftUser(msg_id=123456)


async def test_a_gift_share_theme_refuses_a_backdrop_too():
    with pytest.raises(ValueError):
        await pyrogram.Client.set_share_theme(FakeClient(), backdrop_id=1, gift_id="123456")


async def test_a_no_paid_messages_link_is_exported():
    client = FakeClient([raw.types.ExportedNoPaidMessagesToken(token="abc", url="https://t.me/me?free=abc", expires=1700000000)])

    token = await pyrogram.Client.export_no_paid_messages_token(client, temporary=True)

    assert (client.sent[0].temporary, client.sent[0].revoke) == (True, False)
    assert (token.token, token.link) == ("abc", "https://t.me/me?free=abc")
    assert token.expiration_date.timestamp() == 1700000000


@pytest.mark.parametrize("token", ["abc", "https://t.me/someone?free=abc"])
async def test_a_no_paid_messages_link_is_used_by_token_or_link(token):
    client = FakeClient([raw.types.User(id=5, first_name="Someone", usernames=[], restriction_reason=[])])

    user = await pyrogram.Client.import_no_paid_messages_token(client, 5, token)

    assert (client.sent[0].user_id.user_id, client.sent[0].token) == (5, "abc")
    assert user.id == 5


@pytest.mark.parametrize(
    ("kwargs", "parent"),
    [({}, None), ({"require_payment": True, "refund_charged": True, "chat_id": -100}, raw.types.InputPeerChannel)]
)
async def test_the_no_paid_messages_exception_is_toggled(kwargs, parent):
    client = FakeClient([True])

    assert await pyrogram.Client.toggle_no_paid_messages_exception(client, 5, **kwargs) is True

    sent = client.sent[0]
    assert sent.user_id.user_id == 5
    assert (sent.require_payment, sent.refund_charged) == (kwargs.get("require_payment", False), kwargs.get("refund_charged", False))
    assert type(sent.parent_peer) is (parent or type(None))


async def test_set_my_settings_maps_to_bot_settings():
    client = FakeClient([raw.types.UserEmpty(id=1)])

    assert await pyrogram.Client.set_my_settings(
        client,
        can_join_groups=False,
        has_topic_sidebar=True,
        callback_query_mode="default",
        inline_feedback_share_denominator=10,
    ) is True

    sent = client.sent[0]
    assert isinstance(sent, raw.functions.bots.SetBotSettings)
    assert (sent.nochats, sent.forum_sidebar, sent.callback_mode, sent.inline_feedback) == (True, True, "", 10)
    assert (sent.bot, sent.chat_history, sent.forum_view) == (None, None, None)


@pytest.mark.parametrize("kwargs", [{"callback_query_mode": "always"}, {"inline_feedback_share_denominator": 5}])
async def test_set_my_settings_refuses_bad_values(kwargs):
    client = FakeClient()

    with pytest.raises(ValueError):
        await pyrogram.Client.set_my_settings(client, **kwargs)

    assert client.sent == []


async def test_invite_users_to_bot_takes_one_id_or_a_list():
    client = FakeClient([True, True])

    assert await pyrogram.Client.invite_users_to_bot(client, 9, 5) is True
    await pyrogram.Client.invite_users_to_bot(client, 9, [5, 6])

    assert [u.user_id for u in client.sent[0].users] == [5]
    assert [u.user_id for u in client.sent[1].users] == [5, 6]
    assert client.sent[0].bot.user_id == 9


async def test_send_widget_writes_the_widget_media(no_text):
    client = FakeClient()

    await pyrogram.Client.send_widget(client, 5, "<b>x</b>", height=100, chat_data="c", allow_queries=True, caption="cap")

    sent = client.sent[0]
    assert isinstance(sent, raw.functions.messages.SendMedia)
    media = sent.media
    assert isinstance(media, raw.types.InputMediaWidget)
    assert (media.html, media.width, media.height, media.chat_data, media.allow_queries, media.shared_widget) == ("<b>x</b>", 0, 100, "c", True, None)
    assert sent.message == "cap"


async def test_send_shared_widget_sends_the_widget_by_id(no_text):
    client = FakeClient()

    await pyrogram.Client.send_shared_widget(client, 5, "77", chat_data="c")

    media = client.sent[0].media
    assert isinstance(media, raw.types.InputMediaWidgetId)
    assert (media.widget_id, media.chat_data) == (77, "c")


async def test_widget_data_methods_hit_the_right_rpcs():
    client = FakeClient([True, raw.types.Updates(updates=[], users=[], chats=[], date=0, seq=0), True])

    assert await pyrogram.Client.answer_widget_query(client, "12", "ok") is True
    assert await pyrogram.Client.edit_message_widget_data(client, 5, 9, chat_data="") is True
    assert await pyrogram.Client.edit_shared_widget_data(client, "77", "p", cache_time=60) is True

    answer, edit, shared = client.sent
    assert (answer.query_id, answer.result) == (12, "ok")
    assert (edit.id, edit.chat_data, edit.public_data) == (9, "", None)
    assert (shared.widget_id, shared.public_data, shared.cache_time) == (77, "p", 60)


async def test_edit_message_widget_data_needs_a_message():
    with pytest.raises(ValueError):
        await pyrogram.Client.edit_message_widget_data(FakeClient(), chat_id=5)


async def test_a_session_whose_key_was_refused_is_replaced_with_a_new_key():
    client = TerminateSessionsFakeClient()
    client.loop = asyncio.get_running_loop()
    media = await client.get_session(4, is_media=True)
    main = client.sessions[4]
    media.auth_key_rejected = True

    fresh = await client.get_session(4, is_media=True)
    await asyncio.sleep(0)

    assert fresh is not media and client.sessions[4] is not main
    assert media.stopped and main.stopped


async def test_a_healthy_session_is_handed_out_again():
    client = TerminateSessionsFakeClient()
    media = await client.get_session(4, is_media=True)

    assert await client.get_session(4, is_media=True) is media


class _UnpinClient:
    unpin_chat_message = pyrogram.Client.unpin_chat_message

    def __init__(self, pinned):
        self.pinned = pinned
        self.sent = []

    async def resolve_peer(self, chat_id):
        return raw.types.InputPeerChannel(channel_id=1, access_hash=2)

    async def invoke(self, query, **kwargs):
        self.sent.append(query)
        return SimpleNamespace(full_chat=SimpleNamespace(pinned_msg_id=self.pinned))


async def test_unpin_without_an_id_unpins_the_pinned_message():
    client = _UnpinClient(77)

    await client.unpin_chat_message(1)

    assert client.sent[-1].id == 77


async def test_unpin_without_an_id_and_nothing_pinned_is_an_error():
    with pytest.raises(pyrogram.errors.MessageIdInvalid):
        await _UnpinClient(None).unpin_chat_message(1)


async def test_unpin_with_an_id_asks_nothing_first():
    client = _UnpinClient(77)

    await client.unpin_chat_message(1, 5)

    assert [type(q) for q in client.sent] == [raw.functions.messages.UpdatePinnedMessage]
    assert client.sent[0].id == 5


def _feed_post(post_id, channel_id=9):
    return raw.types.Message(
        id=post_id,
        peer_id=raw.types.PeerChannel(channel_id=channel_id),
        date=1700000000 + post_id,
        restriction_reason=[],
        message="post",
        entities=[],
    )


def _feed_page(*post_ids):
    return raw.types.feed.FeedMessages(
        settings=raw.types.FeedSettings(filter_ids=[]),
        messages=[_feed_post(i) for i in post_ids],
        chats=[],
        users=[],
    )


@pytest.fixture
def feed_posts(monkeypatch):
    async def parse(client, message, users, chats, **kwargs):
        return types.Message(id=message.id)

    monkeypatch.setattr(types.Message, "_parse", staticmethod(parse))


async def test_the_newsfeed_is_walked_page_by_page_without_repeating_a_post(feed_posts):
    client = FakeClient([_feed_page(5, 4, 3), _feed_page(3, 2, 1), _feed_page(1)])

    seen = [m.id async for m in pyrogram.Client.get_newsfeed(client)]

    assert seen == [5, 4, 3, 2, 1]
    assert [type(q) for q in client.sent] == [raw.functions.feed.GetFeed] * 3
    assert client.sent[0].offset_position is None
    assert (client.sent[1].offset_position.id, client.sent[1].offset_position.peer.channel_id) == (3, 9)
    assert client.sent[2].offset_position.id == 1


async def test_the_newsfeed_stops_at_the_limit(feed_posts):
    client = FakeClient([_feed_page(5, 4, 3)])

    seen = [m.id async for m in pyrogram.Client.get_newsfeed(client, limit=2)]

    assert seen == [5, 4]
    assert client.sent[0].limit == 2
    assert len(client.sent) == 1


async def test_the_newsfeed_starts_where_it_is_told_to(feed_posts):
    start = types.NewsfeedPosition(date=datetime.fromtimestamp(1700000000), chat_id=-9, message_id=7)
    client = FakeClient([raw.types.feed.FeedMessagesNotModified(settings=raw.types.FeedSettings(filter_ids=[]))])

    seen = [m async for m in pyrogram.Client.get_newsfeed(client, chat_folder_id=2, from_position=start)]

    assert seen == []
    assert client.sent[0].filter_id == 2
    assert (client.sent[0].offset_position.id, client.sent[0].offset_position.date) == (7, 1700000000)

    client = FakeClient([_feed_page()])
    assert [m async for m in pyrogram.Client.get_newsfeed(client, from_position=start, from_read_position=True)] == []
    assert client.sent[0].offset_position is None
    assert client.sent[0].offset_to_max_read is True


async def test_reading_the_newsfeed_sends_the_position_of_a_channel_post():
    client = FakeClient()
    position = types.NewsfeedPosition(date=datetime.fromtimestamp(1700000000), chat_id=-9, message_id=7)

    assert await pyrogram.Client.read_newsfeed(client, position, chat_folder_id=3) is True

    sent = client.sent[0]
    assert isinstance(sent, raw.functions.feed.ReadFeed)
    assert (sent.filter_id, sent.max_position.id, sent.max_position.peer.channel_id) == (3, 7, 9)

    with pytest.raises(pyrogram.errors.ChannelInvalid):
        await pyrogram.Client.read_newsfeed(
            client, types.NewsfeedPosition(date=datetime.now(), chat_id=5, message_id=1)
        )


async def test_recommended_posts_are_ranked_across_single_posts_and_groups(feed_posts):
    answer = raw.types.feed.ForYouFeed(
        items=[
            raw.types.FeedItemMessage(message=_feed_post(1)),
            raw.types.FeedItemInterestCategories(),
            raw.types.FeedItemMessageGroup(messages=[_feed_post(2), _feed_post(3)]),
            raw.types.FeedItemMessage(message=_feed_post(4)),
        ],
        chats=[],
        users=[],
        recommendation_id=77,
    )
    client = FakeClient([answer, answer])

    feed = await pyrogram.Client.get_recommended_newsfeed(client, limit=10, refresh=True)

    assert (client.sent[0].limit, client.sent[0].refresh, client.sent[0].query) == (10, True, None)
    assert feed.recommendation_id == 77
    assert [type(i) for i in feed.items] == [
        types.NewsfeedItemMessage,
        types.NewsfeedItemInterestCategories,
        types.NewsfeedItemMessageAlbum,
        types.NewsfeedItemMessage,
    ]
    assert (feed.items[0].recommendation_rank, feed.items[2].first_recommendation_rank) == (1, 2)
    assert [m.id for m in feed.items[2].messages] == [2, 3]
    assert feed.items[3].recommendation_rank == 4

    await pyrogram.Client.search_recommended_newsfeed(client, "cats", limit=5)
    assert (client.sent[1].query, client.sent[1].limit) == ("cats", 5)


async def test_newsfeed_interests_are_read_and_set():
    client = FakeClient([
        raw.types.feed.InterestCategories(
            categories=[
                raw.types.feed.InterestCategory(id=1, title="Tech", emoji="x", emoji_document_id=99),
                raw.types.feed.InterestCategory(id=2, title="Art"),
            ],
            selected=[2],
        ),
        raw.types.feed.InterestCategoriesNotModified(),
        True,
        True,
        True,
    ])

    interests = await pyrogram.Client.get_newsfeed_interest_categories(client)
    unchanged = await pyrogram.Client.get_newsfeed_interest_categories(client)

    assert [(c.id, c.title, c.custom_emoji_id) for c in interests.categories] == [(1, "Tech", "99"), (2, "Art", None)]
    assert interests.selected_category_ids == [2]
    assert (unchanged.categories, unchanged.selected_category_ids) == ([], [])

    assert await pyrogram.Client.set_newsfeed_interest_categories(client, [1, 2]) is True
    assert client.sent[2].category_ids == [1, 2]

    await pyrogram.Client.set_newsfeed_message_interest(client, -9, 4, True)
    await pyrogram.Client.set_newsfeed_message_interest(client, -9, 4, False)
    assert [type(q) for q in client.sent[3:]] == [raw.functions.feed.LikePost, raw.functions.feed.DislikePost]
    assert (client.sent[3].peer.channel_id, client.sent[3].msg_id) == (9, 4)


async def test_newsfeed_ads_are_parsed_with_their_placement():
    ad = raw.types.SponsoredMessage(
        random_id=b"ad",
        url="https://example.com",
        title="Title",
        message="Body",
        button_text="Open",
        can_report=True,
        color=raw.types.PeerColor(color=3, background_emoji_id=8),
        min_display_duration=1,
        max_display_duration=5,
    )
    client = FakeClient([
        raw.types.messages.SponsoredMessages(messages=[ad], chats=[], users=[], posts_between=6),
        raw.types.messages.SponsoredMessages(messages=[], chats=[], users=[], posts_between=6, first_after_posts=2),
        raw.types.messages.SponsoredMessagesEmpty(),
    ])

    ads = await pyrogram.Client.get_newsfeed_sponsored_messages(client, for_recommendations=True)
    placed = await pyrogram.Client.get_newsfeed_sponsored_messages(client)
    empty = await pyrogram.Client.get_newsfeed_sponsored_messages(client)

    assert client.sent[0].for_you is True
    assert (ads.messages_before_first, ads.messages_between) == (6, 6)
    assert (placed.messages_before_first, placed.messages_between) == (2, 6)
    assert (empty.messages, empty.messages_before_first, empty.messages_between) == ([], 0, 0)

    message = ads.messages[0]
    assert (message.id, message.title, message.text, message.url, message.button_text) == (
        b"ad", "Title", "Body", "https://example.com", "Open"
    )
    assert (message.is_recommended, message.can_be_reported) == (False, True)
    assert (message.accent_color_id, message.background_custom_emoji_id) == (3, "8")
    assert (message.entities, message.photo, message.media) == (None, None, None)
    assert (message.min_display_duration, message.max_display_duration) == (1, 5)


async def test_newsfeed_ads_are_viewed_clicked_and_reported():
    client = FakeClient([
        True,
        True,
        raw.types.channels.SponsoredMessageReportResultChooseOption(
            title="Why?", options=[raw.types.SponsoredMessageReportOption(text="Spam", option=b"1")]
        ),
        raw.types.channels.SponsoredMessageReportResultAdsHidden(),
        raw.types.channels.SponsoredMessageReportResultReported(),
    ])

    assert await pyrogram.Client.view_newsfeed_sponsored_message(client, b"ad") is True
    assert await pyrogram.Client.click_newsfeed_sponsored_message(client, b"ad", is_media_click=True) is True
    asked = await pyrogram.Client.report_newsfeed_sponsored_message(client, b"ad")
    hidden = await pyrogram.Client.report_newsfeed_sponsored_message(client, b"ad", asked.options[0].id)
    reported = await pyrogram.Client.report_newsfeed_sponsored_message(client, b"ad", b"1")

    assert client.sent[0].random_id == b"ad"
    assert (client.sent[1].media, client.sent[1].fullscreen) == (True, False)
    assert (client.sent[2].option, client.sent[3].option) == (b"", b"1")
    assert (asked.status, asked.title) == (enums.SponsoredMessageReportStatus.OPTION_REQUIRED, "Why?")
    assert [(o.id, o.text) for o in asked.options] == [(b"1", "Spam")]
    assert hidden.status == enums.SponsoredMessageReportStatus.ADS_HIDDEN
    assert reported.status == enums.SponsoredMessageReportStatus.REPORTED


async def test_a_bot_edits_its_profile_widget_data():
    client = FakeClient([True, True])

    assert await pyrogram.Client.edit_bot_profile_widget_data(client, "{}", cache_time=60) is True
    assert await pyrogram.Client.edit_bot_profile_widget_chat_data(client, 5, "mine") is True

    assert isinstance(client.sent[0], raw.functions.bots.EditProfileWidgetData)
    assert (client.sent[0].public_data, client.sent[0].cache_time) == ("{}", 60)
    assert isinstance(client.sent[1], raw.functions.bots.EditProfileWidgetChatData)
    assert (client.sent[1].user_id.user_id, client.sent[1].chat_data) == (5, "mine")


async def test_a_user_reads_and_queries_a_bot_profile_widget():
    wallet = types.WidgetQueryWallet(address="UQme", amount="12", public_key="0a0b", state_init="AQI=")
    client = FakeClient([
        raw.types.messages.WidgetPublicData(hash=1, data="{}", period=30),
        raw.types.messages.WidgetPublicDataNotModified(period=45),
        raw.types.messages.BotWidgetQueryAnswer(result="done"),
        raw.types.messages.BotWidgetQueryAnswer(),
        raw.types.messages.BotWidgetQueryAnswer(),
    ])

    fresh = await pyrogram.Client.get_bot_profile_widget_public_data(client, 5)
    same = await pyrogram.Client.get_bot_profile_widget_public_data(client, 5)

    assert isinstance(client.sent[0], raw.functions.bots.GetProfileWidgetPublicData)
    assert (fresh.data, fresh.poll_period, same.data, same.poll_period) == ("{}", 30, None, 45)

    answers = [
        await pyrogram.Client.get_bot_profile_widget_query_answer(client, 5, query_type, b"go")
        for query_type in (
            types.WidgetQueryTypeData(with_wallet=True),
            types.WidgetQueryTypeSignData(wallet=wallet, sign_data="{}"),
            types.WidgetQueryTypeSentTransaction(wallet=wallet, msg_hash="h"),
        )
    ]

    assert answers == ["done", "", ""]
    assert (client.sent[2].bot.user_id, client.sent[2].data, client.sent[2].query_type.with_wallet) == (5, b"go", True)
    signed = client.sent[3].query_type
    assert (signed.sign_data.data, signed.wallet.balance, signed.wallet.public_key, signed.wallet.state_init) == (
        "{}", 12, b"\x0a\x0b", b"\x01\x02"
    )
    assert types.WidgetQueryWallet._parse(signed.wallet).state_init == "AQI="
    assert client.sent[4].query_type.msg_hash == "h"
    assert raw.types.WidgetQueryTypeSignData.read(BytesIO(signed.write()[4:])).wallet.address == "UQme"

    with pytest.raises(NotImplementedError):
        types.WidgetQueryType().write()


async def test_ton_staking_is_read_and_prepared():
    prepared = raw.types.wallet.StakingPrepared(destination="UQpool", value=9, body=b"b")
    client = FakeClient([
        raw.types.wallet.StakingInfo(
            apr=0.1, staked=5, available=4, pending_ton=1, round_closes_at=1700000000, deposits_closed=True
        ),
        prepared,
        prepared,
        prepared,
    ])

    info = await pyrogram.Client.get_ton_wallet_staking_info(client)
    stake = await pyrogram.Client.get_ton_wallet_stake_transaction(client, 2_000_000_000)
    await pyrogram.Client.get_ton_wallet_stake_transaction(client, 7, stake_all=True)
    await pyrogram.Client.get_ton_wallet_unstake_transaction(client, 7, withdraw_all=True)

    assert (info.is_halted, info.are_deposits_closed, info.annual_rate) == (False, True, 0.1)
    assert (info.staked_amount, info.available_amount, info.pending_amount) == (5, 4, 1)
    assert info.round_close_date == utils.timestamp_to_datetime(1700000000)
    assert (stake.destination_address, stake.gram_amount, stake.body) == ("UQpool", 9, b"b")
    assert (client.sent[1].amount, client.sent[1].stake_all) == (2_000_000_000, False)
    assert (client.sent[2].amount, client.sent[2].stake_all) == (0, True)
    assert isinstance(client.sent[3], raw.functions.wallet.Unstake)
    assert (client.sent[3].amount, client.sent[3].withdraw_all) == (0, True)


# send_media_group goes through InputMedia*.write() for photos, videos and
# documents. Every album below is the request the per-type upload code it
# replaced used to build, field for field.
class AlbumClient:
    mimetypes = pyrogram.Client.mimetypes
    guess_mime_type = pyrogram.Client.guess_mime_type

    def __init__(self):
        self.sent = []
        self.saved = []
        self.parse_mode = enums.ParseMode.DEFAULT
        self.parser = SimpleNamespace(parse=self._parse)

    @staticmethod
    async def _parse(text, *args, **kwargs):
        return {"message": text, "entities": []}

    async def invoke(self, query, *args, **kwargs):
        self.sent.append(query)

        if isinstance(query, raw.functions.messages.UploadMedia):
            n = len(self.sent)
            stored = SimpleNamespace(id=n, access_hash=n * 10, file_reference=b"ref%d" % n)

            return SimpleNamespace(photo=stored, document=stored)

        return raw.types.Updates(updates=[], users=[], chats=[], date=0, seq=0)

    async def resolve_peer(self, peer_id):
        return PEER

    async def save_file(self, path, progress=None, progress_args=()):
        if path is None:
            return None

        self.saved.append((path, progress, progress_args))

        return raw.types.InputFile(id=len(self.saved), parts=1, name="f", md5_checksum="")

    def rnd_id(self):
        return 1


PEER = raw.types.InputPeerUser(user_id=42, access_hash=5)


def on_progress(current, total):
    pass


def minted(file_type):
    thumbnail = {
        "thumbnail_source": ThumbnailSource.THUMBNAIL,
        "thumbnail_file_type": FileType.PHOTO,
        "thumbnail_size": "m",
        "volume_id": 0,
        "local_id": 0,
    } if file_type == FileType.PHOTO else {}

    return FileId(
        file_type=file_type, dc_id=2, media_id=11, access_hash=22, file_reference=b"fr", **thumbnail
    ).encode()


def stored_photo(n, spoiler=None):
    return raw.types.InputMediaPhoto(
        id=raw.types.InputPhoto(id=n, access_hash=n * 10, file_reference=b"ref%d" % n),
        spoiler=spoiler,
    )


def stored_document(n, **kwargs):
    return raw.types.InputMediaDocument(
        id=raw.types.InputDocument(id=n, access_hash=n * 10, file_reference=b"ref%d" % n),
        **kwargs,
    )


@pytest.fixture
def album(monkeypatch, no_text):
    async def parse_messages(client, messages, *args, **kwargs):
        return []

    monkeypatch.setattr(utils, "parse_messages", parse_messages)

    async def send(media, **kwargs):
        client = AlbumClient()

        await pyrogram.Client.send_media_group(
            client, "me", media, progress=on_progress, progress_args=("x",), **kwargs
        )

        assert isinstance(client.sent[-1], raw.functions.messages.SendMultiMedia)

        return client, client.sent[:-1], [m.media for m in client.sent[-1].multi_media]

    return send


async def test_an_album_photo_from_a_path_a_url_and_a_file_id(album, tmp_path):
    path = tmp_path / "p.jpg"
    path.write_bytes(b"x")
    file_id = minted(FileType.PHOTO)

    client, uploads, media = await album([
        types.InputMediaPhoto(str(path), caption="first", has_spoiler=True),
        types.InputMediaPhoto("https://example.com/p.jpg", has_spoiler=True),
        types.InputMediaPhoto(file_id),
    ])

    assert uploads == [
        raw.functions.messages.UploadMedia(
            peer=PEER,
            media=raw.types.InputMediaUploadedPhoto(
                file=raw.types.InputFile(id=1, parts=1, name="f", md5_checksum=""), spoiler=True
            ),
        ),
        raw.functions.messages.UploadMedia(
            peer=PEER,
            media=raw.types.InputMediaPhotoExternal(url="https://example.com/p.jpg", spoiler=True),
        ),
    ]
    # A URL is uploaded first: an album only takes media Telegram already has.
    assert media == [
        stored_photo(1, spoiler=True),
        stored_photo(2, spoiler=True),
        utils.get_input_media_from_file_id(file_id, FileType.PHOTO),
    ]
    assert client.saved == [(str(path), on_progress, ("x",))]
    assert client.sent[-1].multi_media[0].message == "first"


async def test_an_album_photo_from_an_opened_file_is_uploaded(album, tmp_path):
    path = tmp_path / "p.jpg"
    path.write_bytes(b"x")

    with open(path, "rb") as opened:
        client, uploads, media = await album([types.InputMediaPhoto(opened)])

    assert [type(u.media) for u in uploads] == [raw.types.InputMediaUploadedPhoto]
    assert media == [stored_photo(1)]
    assert client.saved[0][0] is opened


async def test_an_album_video_keeps_its_cover_thumbnail_and_flags(album, tmp_path):
    video, thumb, cover = tmp_path / "v.mp4", tmp_path / "t.jpg", tmp_path / "c.jpg"

    for path in (video, thumb, cover):
        path.write_bytes(b"x")

    client, uploads, media = await album([
        types.InputMediaVideo(
            str(video), thumb=str(thumb), video_cover=str(cover), video_start_timestamp=4,
            width=1, height=2, duration=3, supports_streaming=True, has_spoiler=True, no_sound=True,
        )
    ])

    cover_photo = raw.types.InputPhoto(id=1, access_hash=10, file_reference=b"ref1")

    assert uploads == [
        raw.functions.messages.UploadMedia(
            peer=PEER,
            media=raw.types.InputMediaUploadedPhoto(
                file=raw.types.InputFile(id=1, parts=1, name="f", md5_checksum="")
            ),
        ),
        raw.functions.messages.UploadMedia(
            peer=PEER,
            media=raw.types.InputMediaUploadedDocument(
                file=raw.types.InputFile(id=2, parts=1, name="f", md5_checksum=""),
                thumb=raw.types.InputFile(id=3, parts=1, name="f", md5_checksum=""),
                mime_type="video/mp4",
                spoiler=True,
                nosound_video=True,
                video_cover=cover_photo,
                video_timestamp=4,
                attributes=[
                    raw.types.DocumentAttributeVideo(supports_streaming=True, duration=3, w=1, h=2),
                    raw.types.DocumentAttributeFilename(file_name="v.mp4"),
                ],
            ),
        ),
    ]
    assert media == [stored_document(2, spoiler=True, video_cover=cover_photo, video_timestamp=4)]
    # The cover and the thumbnail report to the same progress callback as the video.
    assert client.saved == [
        (str(cover), on_progress, ("x",)),
        (str(video), on_progress, ("x",)),
        (str(thumb), on_progress, ("x",)),
    ]


async def test_an_album_video_from_a_url_is_uploaded_first(album):
    cover_id = minted(FileType.PHOTO)
    cover = utils.get_input_media_from_file_id(cover_id, FileType.PHOTO).id

    client, uploads, media = await album([
        types.InputMediaVideo(
            "https://example.com/v.mp4", has_spoiler=True, video_cover=cover_id, video_start_timestamp=9
        ),
        types.InputMediaVideo(minted(FileType.VIDEO)),
    ])

    assert uploads == [
        raw.functions.messages.UploadMedia(
            peer=PEER,
            media=raw.types.InputMediaDocumentExternal(
                url="https://example.com/v.mp4", spoiler=True, video_cover=cover, video_timestamp=9
            ),
        ),
    ]
    assert media == [
        stored_document(1, spoiler=True, video_cover=cover, video_timestamp=9),
        utils.get_input_media_from_file_id(minted(FileType.VIDEO), FileType.VIDEO),
    ]


async def test_an_album_file_object_takes_its_mime_type_from_its_file_name(album):
    client, uploads, media = await album([
        types.InputMediaVideo(BytesIO(b"x"), file_name="clip.webm"),
        types.InputMediaVideo(BytesIO(b"x")),
        types.InputMediaDocument(BytesIO(b"x"), file_name="report.pdf"),
        types.InputMediaDocument(BytesIO(b"x")),
    ])

    assert [(u.media.mime_type, u.media.attributes[-1].file_name) for u in uploads] == [
        ("video/webm", "clip.webm"),
        ("video/mp4", "video.mp4"),
        ("application/pdf", "report.pdf"),
        ("application/zip", "file.zip"),
    ]
    assert media == [stored_document(1), stored_document(2), stored_document(3), stored_document(4)]


async def test_an_album_document_from_a_path_a_url_and_a_file_id(album, tmp_path):
    path, thumb = tmp_path / "d.pdf", tmp_path / "t.jpg"
    path.write_bytes(b"x")
    thumb.write_bytes(b"x")
    file_id = minted(FileType.DOCUMENT)

    client, uploads, media = await album([
        types.InputMediaDocument(str(path), thumb=str(thumb)),
        types.InputMediaDocument(str(path), file_name="notes.txt", disable_content_type_detection=False),
        types.InputMediaDocument("https://example.com/d.pdf"),
        types.InputMediaDocument(file_id),
    ])

    assert uploads == [
        raw.functions.messages.UploadMedia(
            peer=PEER,
            media=raw.types.InputMediaUploadedDocument(
                file=raw.types.InputFile(id=1, parts=1, name="f", md5_checksum=""),
                thumb=raw.types.InputFile(id=2, parts=1, name="f", md5_checksum=""),
                mime_type="application/pdf",
                force_file=True,
                attributes=[raw.types.DocumentAttributeFilename(file_name="d.pdf")],
            ),
        ),
        raw.functions.messages.UploadMedia(
            peer=PEER,
            media=raw.types.InputMediaUploadedDocument(
                file=raw.types.InputFile(id=3, parts=1, name="f", md5_checksum=""),
                mime_type="application/pdf",
                force_file=False,
                attributes=[raw.types.DocumentAttributeFilename(file_name="notes.txt")],
            ),
        ),
        raw.functions.messages.UploadMedia(
            peer=PEER,
            media=raw.types.InputMediaDocumentExternal(url="https://example.com/d.pdf"),
        ),
    ]
    assert media == [
        stored_document(1),
        stored_document(2),
        stored_document(3),
        utils.get_input_media_from_file_id(file_id, FileType.DOCUMENT),
    ]


async def test_an_ogg_in_an_album_stays_an_audio_file(album, tmp_path):
    path = tmp_path / "s.ogg"
    path.write_bytes(b"x")

    client, uploads, media = await album([types.InputMediaAudio(str(path), title="t")])

    uploaded = uploads[0].media

    assert uploaded.mime_type == "audio/ogg"
    assert isinstance(uploaded.attributes[0], raw.types.DocumentAttributeAudio)
    assert uploaded.attributes[0].voice is None
    assert media == [stored_document(1)]


@pytest.mark.parametrize(
    "item",
    [
        lambda missing: types.InputMediaPhoto(missing),
        lambda missing: types.InputMediaVideo(missing),
        lambda missing: types.InputMediaDocument(missing),
        lambda missing: types.InputMediaVideo(minted(FileType.VIDEO), video_cover=missing),
    ],
    ids=["photo", "video", "document", "video cover"],
)
async def test_a_missing_file_in_an_album_fails_as_it_always_did(item, no_text, tmp_path):
    class Opening(AlbumClient):
        async def save_file(self, path, progress=None, progress_args=()):
            if isinstance(path, (str, os.PathLike)):
                open(path, "rb").close()  # where the real save_file fails

            return await super().save_file(path, progress, progress_args)

    missing = tmp_path / "missing.jpg"

    # A path object was always uploaded, so it fails as a missing file.
    with pytest.raises(FileNotFoundError):
        await pyrogram.Client.send_media_group(Opening(), "me", [item(missing)])

    # A str that names no file was always read as a file id.
    with pytest.raises(ValueError, match="does not represent an existing local file"):
        await pyrogram.Client.send_media_group(Opening(), "me", [item(str(missing))])


async def test_an_unsupported_album_item_is_refused(album):
    with pytest.raises(ValueError):
        await album([types.InputMediaAnimation("https://example.com/a.gif")])


# InputMedia*.write() is shared with polls and rich messages, which call it
# without a progress callback: what they send must not move.
async def test_poll_media_keeps_its_url_and_its_upload():
    client = AlbumClient()

    from pyrogram.methods.messages.send_poll import SendPoll

    await SendPoll.send_poll(
        client,
        chat_id=1,
        question="Q?",
        options=[
            types.InputPollOption(
                text="a", media=types.InputMediaPhoto("https://example.com/a.jpg")
            ),
            "b",
        ],
        type=enums.PollType.QUIZ,
        correct_option_id=0,
        explanation="because",
        explanation_media=types.InputMediaVideo(minted(FileType.VIDEO), has_spoiler=True),
        description=types.FormattedText(text="d", entities=[]),
        description_media=types.InputMediaDocument("https://example.com/d.pdf"),
    )

    poll = client.sent[-1].media

    assert poll.poll.answers[0].media == raw.types.InputMediaPhotoExternal(url="https://example.com/a.jpg")
    assert poll.solution_media == utils.get_input_media_from_file_id(
        minted(FileType.VIDEO), FileType.VIDEO, has_spoiler=True
    )
    assert poll.attached_media == raw.types.InputMediaDocumentExternal(url="https://example.com/d.pdf")
    assert len(client.sent) == 1


async def test_poll_media_from_a_path_uploads_without_progress(tmp_path):
    video, thumb = tmp_path / "v.mp4", tmp_path / "t.jpg"
    video.write_bytes(b"x")
    thumb.write_bytes(b"x")
    client = AlbumClient()

    written = await types.InputMediaVideo(str(video), thumb=str(thumb), file_name="n.webm").write(
        client=client, chat_id=1
    )

    assert client.sent[0].media.mime_type == "video/mp4"
    assert client.sent[0].media.attributes[-1].file_name == "n.webm"
    assert client.saved == [(str(video), None, ()), (str(thumb), None, ())]
    assert written == stored_document(1)


async def test_poll_option_media_from_an_opened_file_is_uploaded(tmp_path):
    path = tmp_path / "p.jpg"
    path.write_bytes(b"x")
    client = AlbumClient()

    with open(path, "rb") as opened:
        option = await types.InputPollOption(text="a", media=types.InputMediaPhoto(opened)).write(client)

    assert isinstance(client.sent[0].media, raw.types.InputMediaUploadedPhoto)
    assert option.media == stored_photo(1)


async def test_a_rich_block_photo_still_uploads_a_url_itself():
    client = AlbumClient()

    written = await utils.build_input_rich_message(
        client,
        types.InputRichMessage(
            blocks=[types.InputRichBlockPhoto(photo=types.InputMediaPhoto("https://example.com/p.jpg"))]
        ),
    )

    assert client.sent == [
        raw.functions.messages.UploadMedia(
            peer=raw.types.InputPeerSelf(),
            media=raw.types.InputMediaPhotoExternal(url="https://example.com/p.jpg"),
        )
    ]
    assert written.blocks[0].photo_id == 1


# resolve_peer: a user or channel seen only as a min peer (no access hash) in a
# group can still be reached through a cached message it sent there.
GROUP_ID = utils.get_channel_id(500)
GROUP_PEER = raw.types.InputPeerChannel(channel_id=500, access_hash=99)
USER_ID = 777
CHANNEL_ID = utils.get_channel_id(900)


def cached(msg_id, sender_user=None, sender_channel=None, chat_type=enums.ChatType.SUPERGROUP, chat_id=GROUP_ID):
    if sender_user is not None:
        from_id = raw.types.PeerUser(user_id=sender_user)
    else:
        from_id = raw.types.PeerChannel(channel_id=utils.get_raw_peer_id(sender_channel))

    return SimpleNamespace(
        id=msg_id,
        chat=SimpleNamespace(id=chat_id, type=chat_type),
        from_user=SimpleNamespace(id=sender_user) if sender_user is not None else None,
        sender_chat=SimpleNamespace(id=sender_channel) if sender_channel is not None else None,
        raw=SimpleNamespace(from_id=from_id),
    )


class ResolvingClient:
    is_connected = True
    CHANNEL_MESSAGE_LINK_RE = pyrogram.Client.CHANNEL_MESSAGE_LINK_RE
    _resolve_peer_from_message_cache = pyrogram.Client._resolve_peer_from_message_cache

    def __init__(self, stored=None, fetched=None, error=None, messages=()):
        from pyrogram.client import Cache

        self.stored = dict(stored or {GROUP_ID: GROUP_PEER})
        self.fetched = fetched or {}
        self.error = error
        self.sent = []
        self.message_cache = Cache(100)

        for message in messages:
            self.message_cache[(message.chat.id, message.id)] = message

        self.storage = SimpleNamespace(get_peer_by_id=self._get_peer_by_id)

    async def _get_peer_by_id(self, peer_id):
        return self.stored[peer_id]

    async def invoke(self, query, *args, **kwargs):
        self.sent.append(query)

        if self.error is not None:
            raise self.error

        self.stored.update(self.fetched)

        return []

    async def fetch_peers(self, peers):
        return False


async def resolve(client, peer_id):
    return await pyrogram.Client.resolve_peer(client, peer_id)


async def test_a_min_user_resolves_through_the_newest_message_it_sent():
    client = ResolvingClient(messages=[cached(10, sender_user=USER_ID), cached(11, sender_user=USER_ID)])

    assert await resolve(client, USER_ID) == raw.types.InputPeerUserFromMessage(
        peer=GROUP_PEER, msg_id=11, user_id=USER_ID
    )
    assert isinstance(client.sent[0], raw.functions.users.GetUsers), "the network is still asked first"


async def test_a_channel_the_server_refuses_resolves_through_its_post():
    from pyrogram.errors import ChannelInvalid

    client = ResolvingClient(
        error=ChannelInvalid(), messages=[cached(12, sender_channel=CHANNEL_ID)]
    )

    assert await resolve(client, CHANNEL_ID) == raw.types.InputPeerChannelFromMessage(
        peer=GROUP_PEER, msg_id=12, channel_id=900
    )


async def test_a_known_peer_never_comes_from_the_cache():
    stored = raw.types.InputPeerUser(user_id=USER_ID, access_hash=1)
    messages = [cached(10, sender_user=USER_ID)]

    known = ResolvingClient(stored={GROUP_ID: GROUP_PEER, USER_ID: stored}, messages=messages)
    fetched = ResolvingClient(fetched={USER_ID: stored}, messages=messages)

    assert await resolve(known, USER_ID) is stored
    assert known.sent == []
    assert await resolve(fetched, USER_ID) is stored


async def test_without_a_usable_message_the_old_errors_stay():
    from pyrogram.errors import ChannelInvalid, PeerIdInvalid

    unusable = [
        cached(1, sender_user=USER_ID, chat_type=enums.ChatType.PRIVATE, chat_id=USER_ID),
        cached(2, sender_user=USER_ID, chat_id=utils.get_channel_id(501)),  # chat not stored
        cached(3, sender_user=USER_ID + 1),
    ]
    client = ResolvingClient(messages=unusable)
    client.message_cache[(GROUP_ID, "ephemeral", 4)] = cached(4, sender_user=USER_ID)

    with pytest.raises(PeerIdInvalid):
        await resolve(client, USER_ID)

    with pytest.raises(ChannelInvalid):
        await resolve(ResolvingClient(error=ChannelInvalid()), CHANNEL_ID)


async def test_a_basic_group_is_not_looked_up_in_the_cache():
    from pyrogram.errors import PeerIdInvalid

    client = ResolvingClient(messages=[cached(1, sender_channel=-123)])

    with pytest.raises(PeerIdInvalid):
        await resolve(client, -123)


# reorder_active_usernames picks the request by whose usernames they are.
@pytest.mark.parametrize(
    "peer,request_type",
    [
        (raw.types.InputPeerSelf(), raw.functions.account.ReorderUsernames),
        (raw.types.InputPeerUser(user_id=1, access_hash=0), raw.functions.account.ReorderUsernames),
        (raw.types.InputPeerUser(user_id=2, access_hash=3), raw.functions.bots.ReorderUsernames),
        (raw.types.InputPeerChannel(channel_id=4, access_hash=5), raw.functions.channels.ReorderUsernames),
    ],
)
async def test_active_usernames_are_reordered_where_they_belong(peer, request_type):
    client = NewClientMethodsFakeClient([True])
    client.me = SimpleNamespace(id=1)

    async def resolve_peer(chat_id):
        return peer

    client.resolve_peer = resolve_peer

    assert await pyrogram.Client.reorder_active_usernames(client, "x", ["b", "a"]) is True

    query = client.sent[0]

    assert type(query) is request_type
    assert query.order == ["b", "a"]
    query.write()


async def test_a_basic_group_has_no_usernames_to_reorder():
    client = NewClientMethodsFakeClient()
    client.me = None

    async def resolve_peer(chat_id):
        return raw.types.InputPeerChat(chat_id=1)

    client.resolve_peer = resolve_peer

    with pytest.raises(ValueError):
        await pyrogram.Client.reorder_active_usernames(client, -1, ["a"])

    assert client.sent == []


async def test_a_channel_post_never_answers_for_a_user_with_the_same_raw_id():
    from pyrogram.errors import PeerIdInvalid

    # Parsing filled from_user from the users dict by raw id, so a channel whose
    # raw id equals a user's looked like that user.
    post = cached(13, sender_channel=utils.get_channel_id(USER_ID))
    post.from_user = SimpleNamespace(id=USER_ID)

    with pytest.raises(PeerIdInvalid):
        await resolve(ResolvingClient(messages=[post]), USER_ID)


# A peer resolved from the message cache is an InputPeerUserFromMessage or an
# InputPeerChannelFromMessage. Every method that branches on the peer's type has
# to take it down the user or the channel path, never the basic-group one.
USER_FROM_MESSAGE = raw.types.InputPeerUserFromMessage(peer=GROUP_PEER, msg_id=11, user_id=USER_ID)
CHANNEL_FROM_MESSAGE = raw.types.InputPeerChannelFromMessage(peer=GROUP_PEER, msg_id=12, channel_id=900)


class Answered(Exception):
    """Stands in for the server: the first request is all a test needs."""


class FromMessageClient:
    INVITE_LINK_RE = pyrogram.Client.INVITE_LINK_RE

    def __init__(self, answers=()):
        self.sent = []
        self.answers = list(answers)
        self.me = SimpleNamespace(id=1, is_bot=True)
        self.parse_mode = enums.ParseMode.DEFAULT

    async def resolve_peer(self, peer_id):
        return {
            "user": USER_FROM_MESSAGE,
            "channel": CHANNEL_FROM_MESSAGE,
            "group": raw.types.InputPeerChat(chat_id=5),
        }[peer_id]

    async def invoke(self, query, *args, **kwargs):
        self.sent.append(query)

        if self.answers:
            return self.answers.pop(0)

        raise Answered

    async def save_file(self, *args, **kwargs):
        return raw.types.InputFile(id=1, parts=1, name="f", md5_checksum="")

    def rnd_id(self):
        return 1


async def first_request(method, *args, answers=(), **kwargs):
    client = FromMessageClient(answers)
    call = getattr(pyrogram.Client, method)(client, *args, **kwargs)

    with pytest.raises(Answered):
        if inspect.isasyncgen(call):
            async for _ in call:
                pass
        else:
            await call

    return client.sent[len(answers)]


@pytest.mark.parametrize(
    "method,args,kwargs,request_type",
    [
        ("get_chat", ("user",), {"force_full": False}, raw.functions.users.GetUsers),
        ("get_chat", ("user",), {"force_full": True}, raw.functions.users.GetFullUser),
        ("get_chat", ("channel",), {"force_full": False}, raw.functions.channels.GetChannels),
        ("get_chat", ("channel",), {"force_full": True}, raw.functions.channels.GetFullChannel),
        ("ban_chat_member", ("channel", "user"), {}, raw.functions.channels.EditBanned),
        ("delete_message_reaction", ("group", 1), {"user_id": "user"}, raw.functions.messages.DeleteParticipantReaction),
        ("delete_message_reaction", ("group", 1), {"actor_chat_id": "channel"}, raw.functions.messages.DeleteParticipantReaction),
        ("delete_all_message_reactions", ("group",), {"user_id": "user"}, raw.functions.messages.DeleteParticipantReactions),
        ("delete_all_message_reactions", ("group",), {"actor_chat_id": "channel"}, raw.functions.messages.DeleteParticipantReactions),
        ("delete_chat_photo", ("channel",), {}, raw.functions.channels.EditPhoto),
        ("get_chat_member", ("group", "user"), {}, raw.functions.messages.GetFullChat),
        ("get_chat_member", ("channel", "user"), {}, raw.functions.channels.GetParticipant),
        ("get_chat_members_count", ("channel",), {}, raw.functions.channels.GetFullChannel),
        ("get_similar_channels", ("channel",), {}, raw.functions.channels.GetChannelRecommendations),
        ("leave_chat", ("channel",), {}, raw.functions.channels.LeaveChannel),
        ("set_chat_accent_color", ("channel", 1), {}, raw.functions.channels.UpdateColor),
        ("set_chat_description", ("channel", "d"), {}, raw.functions.messages.EditChatAbout),
        ("set_chat_discussion_group", ("channel", "channel"), {}, raw.functions.channels.SetDiscussionGroup),
        ("set_chat_photo", ("channel",), {"photo": BytesIO(b"x")}, raw.functions.channels.EditPhoto),
        ("set_chat_title", ("channel", "t"), {}, raw.functions.channels.EditTitle),
        ("transfer_chat_ownership", ("channel", "user", "pw"), {}, raw.functions.account.GetPassword),
        ("unpin_chat_message", ("channel",), {}, raw.functions.channels.GetFullChannel),
        ("delete_messages", ("channel", 1), {}, raw.functions.channels.DeleteMessages),
        ("get_messages", ("channel", 1), {}, raw.functions.channels.GetMessages),
        ("get_messages", ("channel",), {"pinned": True}, raw.functions.channels.GetMessages),
        ("read_chat_history", ("channel",), {}, raw.functions.channels.ReadHistory),
        ("get_call_members", ("channel",), {}, raw.functions.channels.GetFullChannel),
        ("check_username", ("channel", "x"), {}, raw.functions.channels.CheckUsername),
        ("get_chat_photos", ("channel",), {}, raw.functions.channels.GetFullChannel),
        ("get_chat_photos_count", ("channel",), {}, raw.functions.channels.GetFullChannel),
        ("get_common_chats", ("user",), {}, raw.functions.messages.GetCommonChats),
        ("set_personal_channel", ("channel",), {}, raw.functions.account.UpdatePersonalChannel),
        ("reorder_active_usernames", ("user", ["a"]), {}, raw.functions.bots.ReorderUsernames),
        ("reorder_active_usernames", ("channel", ["a"]), {}, raw.functions.channels.ReorderUsernames),
    ],
)
async def test_a_peer_from_the_message_cache_takes_its_own_type_path(method, args, kwargs, request_type):
    query = await first_request(method, *args, **kwargs)

    assert type(query) is request_type
    query.write()


async def test_a_channel_from_a_message_is_named_through_that_message():
    expected = raw.types.InputChannelFromMessage(peer=GROUP_PEER, msg_id=12, channel_id=900)

    history = await first_request("delete_chat_history", "channel")

    stories = raw.types.stories.Stories(
        count=1, stories=[raw.types.StoryItemDeleted(id=1)], chats=[], users=[]
    )
    pinned = await first_request("get_pinned_stories", "channel", answers=[stories])

    assert history.channel == expected
    assert pinned == raw.functions.channels.GetChannels(id=[expected])


async def test_a_mentioned_user_from_a_message_is_named_through_that_message():
    message = types.InputRichMessage(
        blocks=[types.InputRichBlockParagraph(text=raw.types.TextMentionName(text=raw.types.TextPlain(text="u"), user_id=0))]
    )
    client = FromMessageClient()
    client.resolve_peer = lambda peer_id: asyncio.sleep(0, USER_FROM_MESSAGE)

    await message._upload(client)

    assert message._users == [
        raw.types.InputUserFromMessage(peer=GROUP_PEER, msg_id=11, user_id=USER_ID)
    ]


async def test_story_privacy_keeps_peers_from_messages_in_their_lists():
    query = await first_request(
        "edit_story_privacy", "user", 1,
        privacy=enums.StoriesPrivacyRules.SELECTED_USERS, allowed_users=["user"],
    )

    assert query.privacy_rules[0] == raw.types.InputPrivacyValueAllowUsers(users=[USER_FROM_MESSAGE])


async def test_a_short_sent_message_to_a_user_from_a_message_is_a_private_chat(monkeypatch):
    sent = raw.types.UpdateShortSentMessage(id=5, pts=1, pts_count=1, date=0, out=True)
    client = FromMessageClient([sent])
    client.me = None
    client.link_preview_options = None

    async def parse_text_entities(*args, **kwargs):
        return {"message": "hi", "entities": None}

    monkeypatch.setattr(utils, "parse_text_entities", parse_text_entities)

    message = await pyrogram.Client.send_message(client, "user", "hi")

    assert (message.chat.id, message.chat.type) == (USER_ID, enums.ChatType.PRIVATE)


def test_peers_with_an_access_hash_still_become_the_same_input_objects():
    assert utils.input_peer_to_input_user(
        raw.types.InputPeerUser(user_id=1, access_hash=2)
    ) == raw.types.InputUser(user_id=1, access_hash=2)
    assert utils.input_peer_to_input_channel(
        raw.types.InputPeerChannel(channel_id=3, access_hash=4)
    ) == raw.types.InputChannel(channel_id=3, access_hash=4)
