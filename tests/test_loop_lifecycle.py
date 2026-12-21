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

"""A client outlives the event loop it was started on.

Every check runs the client offline: the session is a stub and the stored
session is already authorised, so ``start``/``stop`` walk their real path
without a socket.
"""

import asyncio
import errno
import gc
import itertools
import logging
import socket
import struct
import threading
import time
from types import SimpleNamespace

import pytest

import pyrogram
import pyrogram.client
from pyrogram import raw
from pyrogram.errors import ListenerTimeout
from pyrogram.file_id import FileType
from pyrogram.handlers import RawUpdateHandler
from pyrogram.methods.auth import connect as connect_module
from pyrogram.methods.messages import stream_media as stream_media_module
from pyrogram.methods.messages.stream_media import StreamMedia
from pyrogram.methods.rate_limiter import TokenBucket
from pyrogram.session.session import Result, Session
from pyrogram.storage import HybridStorage, MemoryStorage
from tests.test_storage import FakeRemote


class OfflineSession:
    def __init__(self, client, *args, **kwargs):
        self.client = client
        self.results = {}
        self.last_used = 0

    async def start(self):
        pass

    async def stop(self):
        pass

    async def invoke(self, query, *args, **kwargs):
        return SimpleNamespace()


async def _authorised_session_string(server_address="149.154.167.51", port=443):
    storage = MemoryStorage("seed")
    await storage.open()

    await storage.dc_id(2)
    await storage.api_id(1)
    await storage.test_mode(False)
    await storage.auth_key(b"\1" * 256)
    await storage.user_id(1)
    await storage.is_bot(False)
    await storage.server_address(server_address)
    await storage.port(port)

    try:
        return await storage.export_session_string()
    finally:
        await storage.close()


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setattr(connect_module, "Session", OfflineSession)

    client = pyrogram.Client(
        "loops", api_id=1, api_hash="x", workers=2,
        session_string=asyncio.run(_authorised_session_string())
    )

    async def get_me():
        return SimpleNamespace(id=1, is_bot=False, is_premium=False)

    client.get_me = get_me

    seen = []

    async def on_raw(_, update, users, chats):
        seen.append(update)

    # stop() drops handlers unless told otherwise, so every run adds this one back
    client.raw_handler = RawUpdateHandler(on_raw)
    client.seen = seen

    yield client

    if client.is_initialized or client.is_connected:
        asyncio.run(client.stop())


async def _wait_until(predicate, timeout=2):
    async def poll():
        while not predicate():
            await asyncio.sleep(0.005)

    await asyncio.wait_for(poll(), timeout)


async def _exercise(app, tag):
    """Drive every primitive a stopped-and-restarted client waits on."""
    app.add_handler(app.raw_handler)
    await _wait_until(lambda: app.raw_handler in app.dispatcher.groups.get(0, []))

    # handler workers are parked on the update queue
    await asyncio.sleep(0.01)
    await app.dispatcher.updates_queue.put((tag, {}, {}))
    await _wait_until(lambda: tag in app.seen)

    # a transfer that has to queue for a slot
    for semaphore in (app.save_file_semaphore, app.get_file_semaphore):
        for _ in range(app.max_concurrent_transmissions):
            await semaphore.acquire()

        waiter = asyncio.create_task(semaphore.acquire())
        await asyncio.sleep(0)
        semaphore.release()
        await asyncio.wait_for(waiter, 2)

        for _ in range(app.max_concurrent_transmissions):
            semaphore.release()

    # a listener that runs out of time, through the registry's reaper
    with pytest.raises(ListenerTimeout):
        await asyncio.wait_for(app.listen(timeout=0.01), 2)


def _errors(caplog):
    return [r for r in caplog.records if r.levelno >= logging.ERROR]


def test_a_client_survives_two_event_loops(app, caplog):
    async def cycle(tag):
        async with app:
            await _exercise(app, tag)

    asyncio.run(cycle("first"))
    asyncio.run(cycle("second"))

    assert app.seen == ["first", "second"]
    assert not app.is_initialized and not app.is_connected
    assert _errors(caplog) == []


def test_start_and_stop_on_separate_event_loops(app, caplog):
    asyncio.run(app.start())
    asyncio.run(app.stop())

    assert not app.is_initialized and not app.is_connected

    async def cycle():
        async with app:
            await _exercise(app, "after")

    asyncio.run(cycle())

    assert app.seen == ["after"]
    assert _errors(caplog) == []


def test_run_works_after_the_last_loop_was_closed(app):
    async def cycle(tag):
        async with app:
            await _exercise(app, tag)

    asyncio.run(cycle("asyncio.run"))
    app.run(cycle("app.run"))

    assert app.seen == ["asyncio.run", "app.run"]


async def test_a_client_restarts_on_the_same_loop(app, caplog):
    for tag in ("one", "two"):
        await app.start()
        await _exercise(app, tag)
        await app.stop(clear_handlers=False)

    assert app.seen == ["one", "two"]
    assert _errors(caplog) == []


async def test_a_reconnect_on_the_same_loop_keeps_its_primitives(app):
    await app.start()
    kept = (app.get_file_semaphore, app.updates_watchdog_event, app.dispatcher.updates_queue)
    await app.stop(clear_handlers=False)

    await app.start()

    try:
        assert (app.get_file_semaphore, app.updates_watchdog_event, app.dispatcher.updates_queue) == kept
    finally:
        await app.stop()


async def test_a_same_loop_stop_still_winds_every_task_down(app):
    await app.start()
    await asyncio.sleep(0.01)

    tasks = [*app.dispatcher.handler_worker_tasks, app.updates_watchdog_task, app.media_pool_reaper_task]

    await app.stop()

    # each one ran to its end through its sentinel or event, none was abandoned
    assert all(task.done() and not task.cancelled() for task in tasks)
    assert app.updates_watchdog_task is None and app.media_pool_reaper_task is None
    assert app.dispatcher.handler_worker_tasks == []
    assert app.dispatcher.updates_queue.empty()


class LoopbackServer:
    """A TCP peer that takes connections and notes when one is closed.

    With ``echo`` it sends every abridged frame back, past the ``0xef`` tag that
    opens a connection, so a request is answered only over a live socket.
    """

    def __init__(self, echo=False):
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        self.echo = echo
        self.accepted = 0
        self.closed = 0
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.listener.accept()
            except OSError:
                return

            self.accepted += 1
            threading.Thread(target=self._hold, args=(conn,), daemon=True).start()

    def _hold(self, conn):
        opened = False

        with conn:
            while True:
                try:
                    data = conn.recv(4096)
                except OSError:
                    data = b""

                if not data:
                    self.closed += 1
                    return

                if self.echo:
                    if not opened:
                        opened = True
                        data = data[1:]

                    try:
                        conn.sendall(data)
                    except OSError:
                        pass

    def wait_closed(self, count, timeout=2):
        deadline = time.monotonic() + timeout

        while self.closed < count and time.monotonic() < deadline:
            time.sleep(0.01)

        return self.closed


@pytest.fixture
def wired_app(monkeypatch):
    """A client on a real Session, Connection and socket; only MTProto is stubbed."""
    server = LoopbackServer()

    async def answered(self, *args, **kwargs):
        return SimpleNamespace()

    monkeypatch.setattr(Session, "send", answered)
    monkeypatch.setattr(Session, "invoke", answered)

    client = pyrogram.Client(
        "wired", api_id=1, api_hash="x", workers=2,
        session_string=asyncio.run(_authorised_session_string("127.0.0.1", server.port))
    )

    async def get_me():
        return SimpleNamespace(id=1, is_bot=False, is_premium=False)

    client.get_me = get_me
    client.server = server

    yield client

    server.listener.close()


def test_a_real_session_stopped_on_a_new_loop_closes_its_socket(wired_app, caplog):
    caplog.set_level(logging.INFO)

    asyncio.run(wired_app.start())
    asyncio.run(wired_app.stop())

    assert not wired_app.is_connected and not wired_app.is_initialized
    assert wired_app.server.wait_closed(1) == 1
    assert "Event loop is closed" not in caplog.text
    assert _errors(caplog) == []


def test_a_real_session_stopped_on_its_own_loop_still_closes_normally(wired_app, caplog):
    caplog.set_level(logging.INFO)

    async def cycle():
        await wired_app.start()
        session = wired_app.session
        await wired_app.stop()
        return session

    session = asyncio.run(cycle())

    assert not wired_app.is_connected
    assert wired_app.server.wait_closed(1) == 1
    assert session.recv_task.done() and session.ping_task.done()
    assert not session.ping_task.cancelled()
    assert "Close exception" not in caplog.text
    assert _errors(caplog) == []


def test_a_real_session_reconnects_on_a_new_loop(wired_app):
    asyncio.run(wired_app.start())
    asyncio.run(wired_app.stop())

    async def cycle():
        async with wired_app:
            await asyncio.sleep(0.01)

    asyncio.run(cycle())

    assert wired_app.server.accepted == 2
    assert wired_app.server.wait_closed(2) == 2


@pytest.fixture
def echo_app(monkeypatch):
    """A client whose sessions are real down to the socket; a request goes out as
    an 8-byte frame and its answer is that frame coming back over the wire."""
    server = LoopbackServer(echo=True)
    ids = itertools.count(1)

    async def send(self, data, wait_response=True, timeout=Session.WAIT_TIMEOUT, retry=0):
        if self.connection is None or self.connection.protocol is None:
            raise OSError("Connection is not established")

        msg_id = next(ids)

        if wait_response:
            self.results[msg_id] = Result()

        await self.connection.send(struct.pack("<q", msg_id))

        if not wait_response:
            return None

        try:
            await asyncio.wait_for(self.results[msg_id].event.wait(), timeout)
        except asyncio.TimeoutError:
            raise TimeoutError("Request timed out")
        finally:
            result = self.results.pop(msg_id, None)

        if result is None or result.value is None:
            raise TimeoutError("Request timed out")

        return result.value

    async def handle_packet(self, packet):
        result = self.results.get(struct.unpack("<q", packet[:8])[0])

        if result is not None:
            result.value = SimpleNamespace()
            result.event.set()

    monkeypatch.setattr(Session, "send", send)
    monkeypatch.setattr(Session, "handle_packet", handle_packet)

    client = pyrogram.Client(
        "echo", api_id=1, api_hash="x", workers=2,
        session_string=asyncio.run(_authorised_session_string("127.0.0.1", server.port))
    )

    async def get_me():
        return SimpleNamespace(id=1, is_bot=False, is_premium=False)

    client.get_me = get_me
    client.server = server

    yield client

    server.listener.close()


async def _timed_invoke(session):
    started = time.monotonic()
    await session.invoke(raw.functions.help.GetConfig())
    return time.monotonic() - started


def test_a_client_started_on_one_loop_answers_on_the_next(echo_app, caplog):
    asyncio.run(echo_app.start())

    async def call():
        return await _timed_invoke(echo_app.session)

    assert asyncio.run(call()) < 1
    assert asyncio.run(call()) < 1

    asyncio.run(echo_app.stop())

    assert not echo_app.is_connected and not echo_app.is_initialized
    # one connection per loop the session ran on, each dropped when it moved on
    assert echo_app.server.accepted == 3
    assert echo_app.server.wait_closed(3) == 3
    assert _errors(caplog) == []


def test_a_media_session_started_on_one_loop_answers_on_the_next(echo_app, caplog):
    media = None

    async def first():
        nonlocal media
        await echo_app.start()
        media = Session(
            echo_app, 2, b"\1" * 256, False, is_media=True,
            server_address="127.0.0.1", port=echo_app.server.port
        )
        await media.start()

    async def call():
        return await asyncio.wait_for(asyncio.gather(*(_timed_invoke(media) for _ in range(3))), 5)

    async def last():
        await media.stop()
        await echo_app.stop()

    asyncio.run(first())
    assert max(asyncio.run(call())) < 1
    asyncio.run(last())

    assert echo_app.server.wait_closed(echo_app.server.accepted) == echo_app.server.accepted
    assert _errors(caplog) == []


async def test_a_session_on_its_own_loop_is_not_restarted(echo_app):
    await echo_app.start()

    try:
        session = echo_app.session
        connection = session.connection

        assert await _timed_invoke(session) < 1
        assert await _timed_invoke(session) < 1

        assert session.connection is connection
        assert echo_app.server.accepted == 1
    finally:
        await echo_app.stop()


def test_concurrent_paced_downloads_share_a_cap_on_every_loop(app):
    async def cycle():
        async with app:
            cap = app._transfer_shared.setdefault("download_in_flight", asyncio.Semaphore(15))

            async def worker():
                async with cap:
                    await asyncio.sleep(0.005)

            # two downloads' workers, more than the cap lets through at once
            await asyncio.wait_for(asyncio.gather(*(worker() for _ in range(30))), 2)

    asyncio.run(cycle())
    asyncio.run(cycle())


async def test_a_semaphore_assigned_before_start_survives_the_first_start(app):
    gate = asyncio.Semaphore(1)
    app.get_file_semaphore = gate

    await app.start()

    try:
        assert app.get_file_semaphore is gate
    finally:
        await app.stop()


def test_a_rate_limit_works_on_every_loop():
    bucket = TokenBucket(rate=1000, burst=1)

    async def contend():
        # the third caller has to queue for the lock the second is holding
        await asyncio.wait_for(asyncio.gather(*(bucket.acquire() for _ in range(3))), 2)

    asyncio.run(contend())
    asyncio.run(contend())


async def test_a_rate_limit_keeps_one_lock_on_its_loop():
    bucket = TokenBucket(rate=1000, burst=1)

    await bucket.acquire()
    lock = bucket._lock
    await asyncio.wait_for(asyncio.gather(*(bucket.acquire() for _ in range(3))), 2)

    assert bucket._lock is lock


def test_hybrid_storage_left_open_flushes_on_a_new_loop(tmp_path, caplog):
    backend = FakeRemote("hybrid-loops")
    storage = HybridStorage("hybrid-loops", backend=backend, workdir=tmp_path, flush_timeout=1)

    async def first():
        await storage.open()
        await storage.dc_id(4)
        await asyncio.wait_for(storage._queue.join(), 2)
        # the writer is now parked on the queue, binding it to this loop

    async def second():
        await storage.dc_id(5)
        await storage.close()

    asyncio.run(first())
    asyncio.run(second())

    assert backend.session["dc_id"] == 5
    assert storage._dropped == 0
    assert _errors(caplog) == []


def test_hybrid_storage_reopens_on_a_new_loop(tmp_path, caplog):
    backend = FakeRemote("hybrid-reopen")
    storage = HybridStorage("hybrid-reopen", backend=backend, workdir=tmp_path, flush_timeout=1)

    async def cycle(dc_id):
        await storage.open()
        await storage.dc_id(dc_id)
        await asyncio.wait_for(storage._queue.join(), 2)
        await storage.close()

    asyncio.run(cycle(4))
    asyncio.run(cycle(5))

    assert backend.session["dc_id"] == 5
    assert _errors(caplog) == []


async def test_hybrid_storage_keeps_its_queue_on_the_same_loop(tmp_path):
    backend = FakeRemote("hybrid-same")
    storage = HybridStorage("hybrid-same", backend=backend, workdir=tmp_path, flush_timeout=1)

    await storage.open()
    queue = storage._queue
    await storage.close()
    await storage.open()

    try:
        assert storage._queue is queue
        await storage.dc_id(6)
    finally:
        await storage.close()

    assert backend.session["dc_id"] == 6


class StreamingClient(StreamMedia):
    def __init__(self, chunks=3):
        self.chunks = chunks
        self.closed = False

    async def get_file(self, file_id, file_size, limit, offset):
        try:
            for i in range(self.chunks):
                yield bytes([i])
        finally:
            # get_file's own cleanup awaits (prefetch tasks, the pool lease)
            await asyncio.sleep(0.01)
            self.closed = True


@pytest.fixture
def document_id(monkeypatch):
    monkeypatch.setattr(
        stream_media_module.FileId,
        "decode",
        staticmethod(lambda _: SimpleNamespace(file_type=FileType.DOCUMENT)),
    )


def _run_collecting_loop_errors(main):
    errors = []

    async def wrapper():
        asyncio.get_running_loop().set_exception_handler(
            lambda loop, context: errors.append(context.get("exception") or context.get("message"))
        )
        await main()

    asyncio.run(wrapper())

    return errors


def test_a_stream_left_open_at_shutdown_finishes_quietly(document_id):
    client = StreamingClient(chunks=10)
    kept = []

    async def main():
        stream = client.stream_media("id")

        async for _ in stream:
            break

        kept.append(stream)

    assert _run_collecting_loop_errors(main) == []
    assert client.closed


def test_a_stream_dropped_in_a_reference_cycle_finishes_quietly(document_id):
    client = StreamingClient(chunks=10)

    async def consume():
        holder = SimpleNamespace()
        holder.me = holder
        holder.stream = client.stream_media("id")

        async for _ in holder.stream:
            break

    async def main():
        await consume()
        gc.collect()
        await asyncio.sleep(0.05)
        gc.collect()
        await asyncio.sleep(0.05)

    assert _run_collecting_loop_errors(main) == []
    assert client.closed


async def test_a_full_stream_still_yields_every_chunk(document_id):
    client = StreamingClient()

    assert [chunk async for chunk in client.stream_media("id")] == [b"\x00", b"\x01", b"\x02"]
    assert client.closed


class DownloadingClient:
    handle_download = pyrogram.Client.handle_download

    def __init__(self):
        self.closed = False

    async def get_file(self, *args, **kwargs):
        try:
            yield b"ab"
            yield b"cd"
        finally:
            self.closed = True


class FullDisk:
    """An in-memory download buffer that refuses every write."""

    def write(self, data):
        raise OSError(errno.ENOSPC, "No space left on device")


async def test_a_failed_write_closes_the_download_at_once(monkeypatch):
    monkeypatch.setattr(pyrogram.client, "BytesIO", FullDisk)
    client = DownloadingClient()

    with pytest.raises(OSError, match="No space left"):
        await client.handle_download((None, "", "file", True, 4, None, ()))

    assert client.closed


async def test_an_in_memory_download_still_returns_every_byte():
    client = DownloadingClient()

    file = await client.handle_download((None, "", "file", True, 4, None, ()))

    assert file.getvalue() == b"abcd"
    assert file.name == "file"
    assert client.closed
