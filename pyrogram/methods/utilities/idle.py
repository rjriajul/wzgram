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
import logging
import os
import signal
import weakref
from signal import signal as signal_fn, SIGINT, SIGTERM, SIGABRT

log = logging.getLogger(__name__)

# Clients between start() and stop(); idle() brings them to the loop it runs on
started_clients: "weakref.WeakSet" = weakref.WeakSet()

# Signal number to name
signals = {
    k: v for v, k in signal.__dict__.items()
    if v.startswith("SIG") and not v.startswith("SIG_")
}


async def idle():
    """Block the main script execution until a signal is received.

        .. include:: /_includes/usable-by/users-bots.rst


    This function will run indefinitely in order to block the main script execution and prevent it from
    exiting while having client(s) that are still running in the background.

    It is useful for event-driven application only, that are, applications which react upon incoming Telegram
    updates through handlers, rather than executing a set of methods sequentially.

    Once a signal is received (e.g.: from CTRL+C) the function will terminate and your main script will continue.
    Don't forget to call :meth:`~pyrogram.Client.stop` for each running client before the script ends.

    Clients started on another event loop that is no longer running, e.g. in an earlier :func:`asyncio.run`,
    move to the loop this function runs on and receive their updates there.

    Example:
        .. code-block:: python

            import asyncio
            from wzgram import Client, idle


            async def main():
                apps = [
                    Client("account1"),
                    Client("account2"),
                    Client("account3")
                ]

                ...  # Set up handlers

                for app in apps:
                    await app.start()

                await idle()

                for app in apps:
                    await app.stop()


            asyncio.run(main())
    """
    for client in list(started_clients):
        client._follow_running_loop()

    task = None

    def signal_handler(signum, __):
        msg = f"Stop signal received ({signals[signum]}). Exiting...\n"
        os.write(2, msg.encode())
        if task:
            task.cancel()

    watched = (SIGINT, SIGTERM, SIGABRT)
    previous = {}

    for s in watched:
        previous[s] = signal_fn(s, signal_handler)

    try:
        while True:
            task = asyncio.create_task(asyncio.sleep(600))

            try:
                await task
            except asyncio.CancelledError:
                break
    finally:
        # left installed, the handler cancels a task that is already done, so the
        # next Ctrl-C does nothing at all - including during the client.stop()
        # that Client.run runs right after this returns
        for s, handler in previous.items():
            if handler is not None:
                signal_fn(s, handler)
