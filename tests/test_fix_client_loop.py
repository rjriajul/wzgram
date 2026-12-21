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

"""Updates follow a started client to the event loop it is used on.

The client runs offline: its session is a stub, and updates are fed through a
real :class:`Session`, the way one read off the wire reaches the client.
"""

import asyncio
import threading
from types import SimpleNamespace

import pytest

import pyrogram
from pyrogram import idle, raw
from pyrogram.handlers import RawUpdateHandler
from pyrogram.methods.auth import connect as connect_module
from pyrogram.session.session import Session
from tests.test_loop_lifecycle import OfflineSession, _authorised_session_string, _errors, _wait_until


class RecordingSession(OfflineSession):
    """Notes every request with the loop it was made on."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.requests = []

    async def invoke(self, query, *args, **kwargs):
        self.requests.append((type(query), asyncio.get_running_loop()))
        return await super().invoke(query, *args, **kwargs)


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setattr(connect_module, "Session", RecordingSession)

    client = pyrogram.Client(
        "follow", api_id=1, api_hash="x", workers=2,
        session_string=asyncio.run(_authorised_session_string())
    )

    async def get_me():
        return SimpleNamespace(id=1, is_bot=False, is_premium=False)

    client.get_me = get_me
    client.seen = []

    async def on_raw(_, update, users, chats):
        client.seen.append((update, asyncio.get_running_loop()))

    client.add_handler(RawUpdateHandler(on_raw))

    yield client

    if client.is_initialized or client.is_connected:
        asyncio.run(client.stop())


def _feed_through_a_session(app):
    session = Session(app, 2, b"\1" * 256, False)
    session._schedule_update(raw.types.UpdateShort(update=raw.types.UpdateConfig(), date=1))


def _update_tasks(app):
    return [*app.dispatcher.handler_worker_tasks, app.updates_watchdog_task, app.media_pool_reaper_task]


def test_an_update_on_the_next_loop_reaches_its_handler_there(app, caplog):
    asyncio.run(app.start())
    old = _update_tasks(app)

    async def use():
        loop = asyncio.get_running_loop()

        _feed_through_a_session(app)
        await _wait_until(lambda: app.seen)

        update, handled_on = app.seen[0]
        assert isinstance(update, raw.types.UpdateConfig)
        assert handled_on is loop

        tasks = _update_tasks(app)
        assert len(app.dispatcher.handler_worker_tasks) == app.workers
        assert all(task.get_loop() is loop for task in tasks)

        await app.stop()
        return tasks

    tasks = asyncio.run(use())

    assert not set(tasks) & set(old)
    # each wound down on its own loop through its sentinel or event
    assert all(task.done() and not task.cancelled() for task in tasks)
    assert _errors(caplog) == []


def test_tasks_left_on_a_loop_still_running_are_cancelled_there(app, caplog):
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()

    try:
        asyncio.run_coroutine_threadsafe(app.start(), loop).result(5)
        old = _update_tasks(app)

        async def use():
            _feed_through_a_session(app)
            await _wait_until(lambda: app.seen)
            await _wait_until(lambda: all(task.done() for task in old))

            assert app.seen[0][1] is asyncio.get_running_loop()

            await app.stop()

        asyncio.run(use())

        assert all(task.cancelled() for task in old)
        assert _errors(caplog) == []
    finally:
        loop.call_soon_threadsafe(loop.stop)
        thread.join(5)
        loop.close()


def test_idle_on_the_next_loop_brings_the_client_there_before_any_request(app, caplog):
    asyncio.run(app.start())

    async def use():
        loop = asyncio.get_running_loop()
        idling = asyncio.create_task(idle())
        await asyncio.sleep(0)

        # nothing has been invoked on this loop: idle() alone moved the client
        assert all(task.get_loop() is loop for task in _update_tasks(app))
        await _wait_until(lambda: (raw.functions.updates.GetState, loop) in app.session.requests)

        _feed_through_a_session(app)
        await _wait_until(lambda: app.seen)
        assert app.seen[0][1] is loop

        idling.cancel()
        await idling
        await app.stop()

    asyncio.run(use())

    assert _errors(caplog) == []


def test_idle_leaves_a_client_on_a_loop_still_running_elsewhere(app, caplog):
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()

    try:
        asyncio.run_coroutine_threadsafe(app.start(), loop).result(5)
        kept = (_update_tasks(app), app.dispatcher.updates_queue)
        requests = len(app.session.requests)

        async def use():
            idling = asyncio.create_task(idle())
            await asyncio.sleep(0.05)
            idling.cancel()
            await idling

        asyncio.run(use())

        assert (_update_tasks(app), app.dispatcher.updates_queue) == kept
        assert all(task.get_loop() is loop and not task.done() for task in kept[0])
        assert len(app.session.requests) == requests

        asyncio.run_coroutine_threadsafe(app.stop(), loop).result(5)
        assert _errors(caplog) == []
    finally:
        loop.call_soon_threadsafe(loop.stop)
        thread.join(5)
        loop.close()


async def test_idle_on_the_starting_loop_moves_nothing(app):
    await app.start()

    try:
        kept = (_update_tasks(app), app.dispatcher.updates_queue)
        requests = len(app.session.requests)

        idling = asyncio.create_task(idle())
        await asyncio.sleep(0.05)
        idling.cancel()
        await idling

        assert (_update_tasks(app), app.dispatcher.updates_queue) == kept
        assert len(app.session.requests) == requests
    finally:
        await app.stop()


async def test_an_update_on_the_starting_loop_keeps_every_task(app):
    await app.start()

    try:
        kept = (_update_tasks(app), app.dispatcher.updates_queue, app.get_file_semaphore)

        _feed_through_a_session(app)
        await _wait_until(lambda: app.seen)

        assert app.seen[0][1] is asyncio.get_running_loop()
        assert (_update_tasks(app), app.dispatcher.updates_queue, app.get_file_semaphore) == kept
    finally:
        await app.stop()
