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

import pytest

import pyrogram
from pyrogram import raw
from pyrogram.errors import IncompleteDownload
from pyrogram.file_id import FileType

CHUNK = 1024 * 1024
SIZE = 3 * CHUNK


class _Session:
    """Serves ``parts[offset // CHUNK]`` for every GetFile, an empty part past the end."""

    def __init__(self, parts):
        self.parts = parts

    async def invoke(self, query, **kwargs):
        index = query.offset // CHUNK
        data = self.parts[index] if index < len(self.parts) else b""
        return raw.types.upload.File(type=raw.types.storage.FileUnknown(), mtime=0, bytes=data)


class _Client:
    get_file = pyrogram.Client.get_file
    handle_download = pyrogram.Client.handle_download
    read_ahead_slots = pyrogram.Client.read_ahead_slots
    MAX_READ_AHEAD_CHUNKS = pyrogram.Client.MAX_READ_AHEAD_CHUNKS
    MEDIA_POOL_CAP = pyrogram.Client.MEDIA_POOL_CAP
    _media_pool = pyrogram.Client._media_pool

    def __init__(self, parts):
        self.name = "test"
        self.get_file_semaphore = asyncio.Semaphore(1)
        self._media_pool_demand = {}
        self._transfer_shared = {}
        self._media_pool_users = {}
        self.me = SimpleNamespace(is_bot=True, is_premium=False)
        self.session = _Session(parts)

    async def get_session(self, dc_id, is_media=False):
        return self.session

    async def _get_media_session_pool(self, dc_id, size):
        return [self.session]


def _file_id():
    return SimpleNamespace(
        file_type=FileType.DOCUMENT, media_id=1, access_hash=1,
        file_reference=b"", thumbnail_size="", dc_id=2,
    )


async def _download(tmp_path, parts, in_memory):
    return await asyncio.wait_for(
        _Client(parts).handle_download(
            (_file_id(), str(tmp_path), "out.bin", in_memory, SIZE, None, ())
        ),
        timeout=10,
    )


@pytest.mark.parametrize(
    "parts",
    [
        [b"x" * 100],                                   # short first part
        [b"a" * CHUNK, b"b" * 100],                     # short part from a pooled worker
        [b"a" * CHUNK, b"b" * CHUNK, b"c" * (CHUNK - 1)],  # one byte missing at the end
    ],
)
async def test_a_short_download_to_disk_fails_and_leaves_no_file(tmp_path, parts):
    with pytest.raises(IncompleteDownload) as info:
        await _download(tmp_path, parts, in_memory=False)

    assert info.value.expected == SIZE
    assert info.value.received == sum(map(len, parts))
    assert not (tmp_path / "out.bin").exists()
    assert not (tmp_path / "out.bin.temp").exists()


@pytest.mark.parametrize("parts", [[b"x" * 100], [b"a" * CHUNK, b"b" * 100]])
async def test_a_short_download_in_memory_fails(tmp_path, parts):
    with pytest.raises(IncompleteDownload) as info:
        await _download(tmp_path, parts, in_memory=True)

    assert info.value.received == sum(map(len, parts))


@pytest.mark.parametrize("in_memory", [False, True])
async def test_a_download_of_the_exact_size_succeeds(tmp_path, in_memory):
    parts = [b"a" * CHUNK, b"b" * CHUNK, b"c" * CHUNK]
    result = await _download(tmp_path, parts, in_memory)

    if in_memory:
        assert result.getvalue() == b"".join(parts)
    else:
        with open(result, "rb") as f:
            assert f.read() == b"".join(parts)


class _UpdatesClient:
    handle_updates = pyrogram.Client.handle_updates

    def __init__(self, invoke):
        self.name = "test"
        self.delivered = []
        self.states = []
        self.invoke = invoke
        outer = self

        class _Dispatcher:
            async def enqueue_update(self, update, users, chats):
                outer.delivered.append(update)
                return True

        self.dispatcher = _Dispatcher()
        self._recover_too_long = lambda key, pts: None

    async def _save_update_state(self, state):
        self.states.append(state)

    async def fetch_peers(self, peers):
        return bool(peers)

    async def resolve_peer(self, peer_id):
        return raw.types.InputPeerChannel(channel_id=5, access_hash=1)


@pytest.mark.parametrize(
    "error",
    [
        ConnectionResetError("reset"),
        pyrogram.errors.InternalServerError("x", rpc_name="updates.GetChannelDifference"),
        pyrogram.errors.ServiceUnavailable(rpc_name="updates.GetChannelDifference"),
        pyrogram.errors.FloodWait(60, rpc_name="updates.GetChannelDifference"),
    ],
)
async def test_a_failed_channel_difference_keeps_the_rest_of_the_batch(error):
    async def invoke(query):
        raise error

    client = _UpdatesClient(invoke)

    await client.handle_updates(raw.types.Updates(
        updates=[
            raw.types.UpdateNewChannelMessage(
                message=raw.types.Message(
                    id=message_id, peer_id=raw.types.PeerChannel(channel_id=5), date=1, message=""
                ),
                pts=message_id + 1, pts_count=1,
            )
            for message_id in (1, 2)
        ],
        users=[raw.types.User(id=1, min=True)], chats=[], date=1700000000, seq=1,
    ))

    assert [update.message.id for update in client.delivered] == [1, 2]
    assert [state[1] for state in client.states] == [3]


@pytest.mark.parametrize(
    "error",
    [OSError("down"), pyrogram.errors.InternalServerError("x", rpc_name="updates.GetDifference")],
)
async def test_a_failed_short_message_difference_is_skipped(error):
    async def invoke(query):
        raise error

    client = _UpdatesClient(invoke)

    await client.handle_updates(raw.types.UpdateShortMessage(
        id=1, user_id=1, message="", pts=5, pts_count=1, date=1700000000,
    ))

    assert client.delivered == []
