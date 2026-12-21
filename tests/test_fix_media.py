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

import io
from types import SimpleNamespace

import pytest

from pyrogram import raw, types
from pyrogram.file_id import FileId, FileType, ThumbnailSource
from pyrogram.methods.messages.copy_media_group import CopyMediaGroup
from pyrogram.types import InputMediaLivePhoto
from pyrogram.types.messages_and_media.sticker import Sticker


def encode(file_type, media_id):
    return FileId(
        file_type=file_type,
        dc_id=2,
        media_id=media_id,
        access_hash=media_id + 1000,
        file_reference=b"ref",
        volume_id=0,
        local_id=0,
        thumbnail_source=ThumbnailSource.LEGACY,
        secret=0,
    ).encode()


class Captured(Exception):
    def __init__(self, request):
        super().__init__("captured")
        self.request = request


class FakeClient:
    def __init__(self, media_group=None):
        self.saved = []
        self.requests = []
        self.media_group = media_group or []
        self.fetch_stickers = False

    async def resolve_peer(self, chat_id):
        return raw.types.InputPeerSelf()

    async def get_media_group(self, chat_id, message_id):
        return self.media_group

    async def save_file(self, source, progress=None, progress_args=()):
        self.saved.append(source)
        return raw.types.InputFile(id=len(self.saved), parts=1, name="f", md5_checksum="")

    def guess_mime_type(self, filename):
        return "video/mp4"

    def rnd_id(self):
        return 1

    async def invoke(self, request, *args, **kwargs):
        self.requests.append(request)

        if isinstance(request, raw.functions.messages.SendMultiMedia):
            raise Captured(request)

        return SimpleNamespace(
            document=SimpleNamespace(id=11, access_hash=12, file_reference=b"v"),
            photo=SimpleNamespace(id=21, access_hash=22, file_reference=b"p"),
        )


def uploads(client):
    return [r for r in client.requests if isinstance(r, raw.functions.messages.UploadMedia)]


# Live photo

@pytest.mark.asyncio
async def test_live_photo_video_file_id_with_local_photo(tmp_path):
    photo = tmp_path / "still.jpg"
    photo.write_bytes(b"jpeg")
    client = FakeClient()

    media = await InputMediaLivePhoto(
        media=encode(FileType.VIDEO, 5), photo=str(photo)
    ).write(client=client)

    assert media.video.id == 5
    assert media.id.id == 21
    assert media.live_photo is True
    assert client.saved == [str(photo)]
    assert len(uploads(client)) == 1
    assert uploads(client)[0].media.video.id == 5


@pytest.mark.asyncio
async def test_live_photo_local_video_with_photo_file_id(tmp_path):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"mp4")
    client = FakeClient()

    media = await InputMediaLivePhoto(
        media=str(video), photo=encode(FileType.PHOTO, 7)
    ).write(client=client)

    assert media.id.id == 7
    assert media.video.id == 11
    assert client.saved == [str(video)]
    assert len(uploads(client)) == 1
    assert isinstance(uploads(client)[0].media, raw.types.InputMediaUploadedDocument)


@pytest.mark.asyncio
async def test_live_photo_file_objects_upload_video_once():
    client = FakeClient()
    video = io.BytesIO(b"mp4")
    video.name = "clip.mp4"
    photo = io.BytesIO(b"jpeg")
    photo.name = "still.jpg"

    media = await InputMediaLivePhoto(media=video, photo=photo).write(client=client)

    assert media.video.id == 11
    assert media.id.id == 21
    assert client.saved == [video, photo]
    video_uploads = [r for r in uploads(client) if isinstance(r.media, raw.types.InputMediaUploadedDocument)]
    assert len(video_uploads) == 1


@pytest.mark.asyncio
async def test_live_photo_non_bytesio_file_object(tmp_path):
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"mp4")
    photo_path = tmp_path / "still.jpg"
    photo_path.write_bytes(b"jpeg")

    client = FakeClient()

    with open(path, "rb") as video, open(photo_path, "rb") as photo:
        media = await InputMediaLivePhoto(media=video, photo=photo).write(client=client)

    assert media.video.id == 11
    assert media.id.id == 21
    assert client.saved == [video, photo]


@pytest.mark.asyncio
async def test_live_photo_file_ids_only_build_request_without_uploads():
    client = FakeClient()

    media = await InputMediaLivePhoto(
        media=encode(FileType.VIDEO, 5), photo=encode(FileType.PHOTO, 7)
    ).write(client=client)

    assert media.id.id == 7
    assert media.video.id == 5
    assert client.saved == []
    assert client.requests == []


@pytest.mark.asyncio
@pytest.mark.parametrize("url", ["https://example.com/clip.mp4", "http://example.com/still.jpg"])
async def test_live_photo_rejects_http_urls(url):
    client = FakeClient()

    with pytest.raises(ValueError, match="HTTP URL"):
        await InputMediaLivePhoto(media=url, photo=encode(FileType.PHOTO, 7)).write(client=client)

    with pytest.raises(ValueError, match="HTTP URL"):
        await InputMediaLivePhoto(media=encode(FileType.VIDEO, 5), photo=url).write(client=client)

    assert client.requests == []


# copy_media_group

def video_message(media_id, cover_id=None, start=None):
    return SimpleNamespace(
        photo=None,
        audio=None,
        document=None,
        video=SimpleNamespace(
            file_id=encode(FileType.VIDEO, media_id),
            video_cover=SimpleNamespace(file_id=encode(FileType.PHOTO, cover_id)) if cover_id else None,
            video_start_timestamp=start,
        ),
        has_media_spoiler=False,
        caption=None,
        caption_entities=None,
    )


async def copy(client, **kwargs):
    with pytest.raises(Captured) as e:
        await CopyMediaGroup.copy_media_group(client, chat_id="me", from_chat_id="src", message_id=1, **kwargs)

    return e.value.request.multi_media


@pytest.mark.asyncio
async def test_copy_media_group_keeps_original_cover_and_timestamp():
    client = FakeClient([video_message(1, cover_id=50, start=3), video_message(2, cover_id=51)])

    multi = await copy(client)

    first, second = multi[0].media, multi[1].media
    assert first.video_cover.id == 50
    assert first.video_timestamp == 3
    assert second.video_cover.id == 51
    assert second.video_timestamp is None


@pytest.mark.asyncio
async def test_copy_media_group_video_covers_and_timestamps_override(tmp_path):
    cover_path = tmp_path / "cover.jpg"
    cover_path.write_bytes(b"jpeg")
    client = FakeClient([video_message(1, cover_id=50, start=3), video_message(2, cover_id=51, start=4)])

    multi = await copy(
        client,
        video_covers=[str(cover_path), None],
        video_start_timestamps=[9, None],
    )

    first, second = multi[0].media, multi[1].media
    assert first.video_cover.id == 21
    assert first.video_timestamp == 9
    assert second.video_cover.id == 51
    assert second.video_timestamp == 4
    assert client.saved == [str(cover_path)]


@pytest.mark.asyncio
async def test_copy_media_group_single_cover_file_id_applies_to_all_videos():
    client = FakeClient([video_message(1), video_message(2, cover_id=51, start=4)])

    multi = await copy(client, video_covers=encode(FileType.PHOTO, 99), video_start_timestamps=0)

    for item in multi:
        assert item.media.video_cover.id == 99
        assert item.media.video_timestamp == 0


@pytest.mark.asyncio
async def test_copy_media_group_single_file_object_cover_is_uploaded_once_for_group():
    client = FakeClient([video_message(1), video_message(2), video_message(3)])
    cover = io.BytesIO(b"jpeg")
    cover.name = "cover.jpg"

    multi = await copy(client, video_covers=cover)

    assert [item.media.video_cover.id for item in multi] == [21, 21, 21]
    assert client.saved == [cover]
    assert len(uploads(client)) == 1


# Sticker premium animation

def sticker_document(file_name=None):
    thumb = raw.types.VideoSize(type="u", w=512, h=512, size=100)
    attributes = []

    if file_name is not None:
        attributes.append(raw.types.DocumentAttributeFilename(file_name=file_name))

    return raw.types.Document(
        id=1,
        access_hash=2,
        file_reference=b"ref",
        date=0,
        mime_type="video/webm",
        size=10,
        dc_id=2,
        attributes=attributes,
        video_thumbs=[thumb],
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "file_name, expected_name",
    [("sticker.webm", "sticker_effect.tgs"), (None, None)],
)
async def test_sticker_premium_animation_is_tgs_effect(file_name, expected_name):
    document = sticker_document(file_name)
    attributes = {type(a): a for a in document.attributes}

    sticker = await Sticker._parse(FakeClient(), document, attributes)

    animation = sticker.premium_animation
    assert animation.mime_type == "application/x-tgsticker"
    assert animation.file_name == expected_name
