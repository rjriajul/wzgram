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
import contextlib
import functools
import inspect
import logging
import math
import os
import platform
import re
import shutil
import sys
import weakref
import time
from collections import OrderedDict
from concurrent.futures.thread import ThreadPoolExecutor
from datetime import datetime, timedelta
from hashlib import sha256
from importlib import import_module
from io import BytesIO, StringIO
from mimetypes import MimeTypes
from pathlib import Path
from typing import Any, AsyncGenerator, BinaryIO, Callable, List, Optional, Type, Union

import pyrogram
from pyrogram import __license__, __version__, enums, raw, utils
from pyrogram.crypto import aes
from pyrogram.crypto.executor import get_crypto_executor
from pyrogram.errors import (
    AuthBytesInvalid,
    BadRequest,
    CDNFileHashMismatch,
    ChannelPrivate,
    FloodPremiumWait,
    FloodWait,
    IncompleteDownload,
    InternalServerError,
    PersistentTimestampInvalid,
    PersistentTimestampOutdated,
    RPCError,
    ServiceUnavailable,
    SessionPasswordNeeded,
    Unauthorized,
    VolumeLocNotFound,
    AuthTokenExpired
)
from pyrogram.handlers.handler import Handler
from pyrogram.methods import Methods
from pyrogram.methods.rate_limiter import AdaptiveBucket, TokenBucket
from pyrogram.qrlogin import QRLogin
from pyrogram.session import Auth, Session
from pyrogram.storage import SQLiteStorage, Storage
from pyrogram.types import LinkPreviewOptions, ListenerRegistry, TermsOfService, User
from pyrogram.utils import ainput

from .connection import Connection, Proxy
from .connection.proxy import ProxyDict, normalize_proxy
from .connection.transport import TCP, TCPAbridged
from .dispatcher import Dispatcher
from .file_id import FileId, FileType, ThumbnailSource
from .mime_types import mime_types
from .parser import Parser
from .session.internals import MsgId

log = logging.getLogger(__name__)


def _plugin_handlers(target: Any) -> Optional[List[tuple]]:
    try:
        handlers = target.handlers

        if not isinstance(handlers, (list, tuple)):
            return None

        pairs = list(handlers)
    except Exception:
        return None

    for pair in pairs:
        if not (isinstance(pair, (tuple, list)) and len(pair) == 2 and isinstance(pair[0], Handler)):
            return None

    return pairs


_handler_executor: Optional[ThreadPoolExecutor] = None


def get_handler_executor() -> ThreadPoolExecutor:
    global _handler_executor

    if _handler_executor is None:
        override = os.environ.get("WZGRAM_HANDLER_WORKERS")

        try:
            size = max(1, int(override)) if override else 0
        except ValueError:
            size = 0

        _handler_executor = ThreadPoolExecutor(
            size or min(16, max(4, (os.cpu_count() or 1) * 2)),
            thread_name_prefix="Handler"
        )

    return _handler_executor


_transfer_budgets: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()


def transfer_budget(size: int) -> asyncio.Semaphore:
    loop = asyncio.get_event_loop()
    budget = _transfer_budgets.get(loop)

    if budget is None:
        budget = asyncio.Semaphore(size)
        _transfer_budgets[loop] = budget

    return budget


class ReadAhead:
    """Borrows read-ahead slots from a client-wide budget and always gives them back.

    The budget is shared by every transfer, so a transfer that ends with chunks
    still buffered — a short read, an early break out of ``stream_media`` — has
    to return those slots or the pool bleeds away one transfer at a time.
    """

    OWN_SLOTS = 2

    __slots__ = ("_budget", "_own", "_cap", "_shared", "_private")

    def __init__(self, budget: asyncio.Semaphore, cap: Optional[int] = None, own: int = 0):
        self._budget = budget
        self._own = asyncio.Semaphore(own) if own else None
        self._cap = asyncio.Semaphore(cap) if cap else None
        self._shared = 0
        self._private = 0

    @property
    def _held(self) -> int:
        return self._shared + self._private

    async def _either(self) -> asyncio.Semaphore:
        if self._own is None:
            await self._budget.acquire()
            return self._budget

        if not self._own.locked():
            await self._own.acquire()
            return self._own

        if not self._budget.locked():
            await self._budget.acquire()
            return self._budget

        waits = {
            asyncio.ensure_future(self._own.acquire()): self._own,
            asyncio.ensure_future(self._budget.acquire()): self._budget,
        }

        try:
            await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
        finally:
            won = [
                slot for wait, slot in waits.items()
                if not wait.cancel() and not wait.cancelled() and wait.exception() is None
            ]

            for slot in won[1:]:
                slot.release()

        return won[0]

    async def acquire(self):
        if self._cap is not None:
            await self._cap.acquire()

        try:
            slot = await self._either()
        except BaseException:
            if self._cap is not None:
                self._cap.release()
            raise

        if slot is self._own:
            self._private += 1
        else:
            self._shared += 1

    def release(self):
        if self._shared:
            self._shared -= 1
            self._budget.release()
        elif self._private:
            self._private -= 1
            self._own.release()
        else:
            return

        if self._cap is not None:
            self._cap.release()

    def release_all(self):
        while self._held:
            self.release()


_pwrite = getattr(os, "pwrite", None)


def write_at(fd: int, data: bytes, offset: int) -> None:
    """Write *data* at *offset* without disturbing the file position.

    ``os.pwrite`` is POSIX-only. On Windows the seek and the write are two
    syscalls with no await between them, so concurrent download workers on the
    event loop cannot interleave.
    """
    view = memoryview(data)

    if _pwrite is not None:
        while view:
            written = _pwrite(fd, view, offset)
            view = view[written:]
            offset += written
        return

    os.lseek(fd, offset, os.SEEK_SET)

    while view:
        view = view[os.write(fd, view):]


def open_download_file(directory: str, path: str, size: int) -> BinaryIO:
    """Create *directory* and open the temporary download file *path*, pre-sized to *size*.

    Every step is a blocking syscall, so the call is made from an executor and
    never on the event loop.
    """
    os.makedirs(directory, exist_ok=True)
    file = open(path, "w+b")

    if size > 0:
        try:
            file.truncate(size)
        except BaseException:
            file.close()
            os.remove(path)
            raise

    return file


def discard_download_file(file: BinaryIO, path: str) -> None:
    """Close and delete the temporary file of a download that did not finish."""
    file.close()
    os.remove(path)


def finish_download_file(file: BinaryIO, path: str, final_path: str) -> None:
    """Close the temporary file of a finished download and move it to *final_path*."""
    file.close()
    shutil.move(path, final_path)


class Client(Methods):
    """wzgram Client, the main means for interacting with Telegram.

    Parameters:
        name (``str``):
            A name for the client, e.g.: "my_account".

        api_id (``int`` | ``str``, *optional*):
            The *api_id* part of the Telegram API key, as integer or string.
            E.g.: 12345 or "12345".

        api_hash (``str``, *optional*):
            The *api_hash* part of the Telegram API key, as string.
            E.g.: "0123456789abcdef0123456789abcdef".

        app_version (``str``, *optional*):
            Application version.
            Defaults to "wzgram x.y.z".

        device_model (``str``, *optional*):
            Device model.
            Defaults to *platform.python_implementation() + " " + platform.python_version()*.

        system_version (``str``, *optional*):
            Operating System version.
            Defaults to *platform.system() + " " + platform.release()*.

        lang_pack (``str``, *optional*):
            Name of the language pack used on the client.
            Defaults to "" (empty string).

        lang_code (``str``, *optional*):
            Code of the language used on the client, in ISO 639-1 standard.
            Defaults to "en".

        system_lang_code (``str``, *optional*):
            Code of the language used on the system, in ISO 639-1 standard.
            Defaults to "en".

        ipv6 (``bool``, *optional*):
            Pass True to connect to Telegram using IPv6.
            If the session was previously used with IPv4,
            the first request will be made via IPv4,
            after which the server address will be updated (works both ways).
            Defaults to False (IPv4).

        proxy (``str`` | ``dict`` | :obj:`~pyrogram.connection.Proxy`, *optional*):
            The Proxy settings as a url, a dict, or one of the
            :obj:`~pyrogram.connection.Proxy` dataclasses.
            E.g.: *dict(scheme="socks5", hostname="11.22.33.44", port=1234, username="user", password="pass")*
            or *"http://11.22.33.44:1234"* or *"socks5://user:pass@11.22.33.44:1234"* or
            *"tg://socks?server=11.22.33.44&port=1234"*.
            The *scheme* can be "socks4", "socks5", "http", "mtproxy" or "web".
            The *username* and *password* can be omitted if the proxy doesn't require authorization.
            A WEB proxy takes *dict(scheme="web", hostname="relay.example.com", secret="...")* and a
            classic MTProxy *dict(scheme="mtproxy", hostname="11.22.33.44", port=443, secret="...")*
            or its ordinary share link *"tg://proxy?server=11.22.33.44&port=443&secret=..."*. A
            secret is read as hex, base64url or base64. The mtproxy scheme also takes an ee-prefixed
            secret, which appends the domain the connection then imitates a TLS session with;
            the web scheme cannot, because the relay speaks obfuscated2 to its own MTProxy and
            never adds the TLS record layer. A secret longer than 16 bytes - dd-prefixed or
            ee-prefixed - asks for random padding, and the transport that sends it is picked
            from the secret, so *proxy* is the only argument either scheme needs.

        test_mode (``bool``, *optional*):
            Enable or disable login to the test servers.
            Only applicable for new sessions and will be ignored in case previously created sessions are loaded.
            Defaults to False.

        bot_token (``str``, *optional*):
            Pass the Bot API token to create a bot session, e.g.: "123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11"
            Only applicable for new sessions.

        session_string (``str``, *optional*):
            Pass a session string to load the session in-memory.
            Implies ``in_memory=True``.

        in_memory (``bool``, *optional*):
            Pass True to start an in-memory session that will be discarded as soon as the client stops.
            In order to reconnect again using an in-memory session without having to login again, you can use
            :meth:`~pyrogram.Client.export_session_string` before stopping the client to get a session string you can
            pass to the ``session_string`` parameter.
            Defaults to False.

        phone_number (``str``, *optional*):
            Pass the phone number as string (with the Country Code prefix included) to avoid entering it manually.
            Only applicable for new sessions.

        phone_code (``str``, *optional*):
            Pass the phone code as string (for test numbers only) to avoid entering it manually.
            Only applicable for new sessions.

        password (``str``, *optional*):
            Pass the Two-Step Verification password as string (if required) to avoid entering it manually.
            Only applicable for new sessions.

        workers (``int``, *optional*):
            Number of maximum concurrent workers for handling incoming updates.
            Defaults to ``min(32, os.cpu_count() + 4)``.

        workdir (``str``, *optional*):
            Define a custom working directory.
            The working directory is the location in the filesystem where wzgram will store the session files.
            Defaults to the parent directory of the main script.

        plugins (``dict``, *optional*):
            Smart Plugins settings as dict, e.g.: *dict(root="plugins")*.

        parse_mode (:obj:`~pyrogram.enums.ParseMode`, *optional*):
            Set the global parse mode of the client. By default, texts are parsed using both Markdown and HTML styles.
            You can combine both syntaxes together.

        no_updates (``bool``, *optional*):
            Pass True to disable incoming updates.
            When updates are disabled the client can't receive messages or other updates.
            Useful for batch programs that don't need to deal with updates.
            Defaults to False (updates enabled and received).

        skip_updates (``bool``, *optional*):
            Pass True to skip pending updates that arrived while the client was offline.
            Doesn't work if *in_memory* is set to True.
            Skipped updates can still be fetched on demand with :meth:`~pyrogram.Client.recover_gaps`.
            Defaults to True.

        takeout (``bool``, *optional*):
            Pass True to let the client use a takeout session instead of a normal one, implies *no_updates=True*.
            Useful for exporting Telegram data. Methods invoked inside a takeout session (such as get_chat_history,
            download_media, ...) are less prone to throw FloodWait exceptions.
            Only available for users, bots will ignore this parameter.
            Defaults to False (normal session).

        retries (``int``, *optional*):
            Set how many times a request is sent again after a network failure or a server error before it raises.
            Useful when the connection is lost for a few minutes.
            Defaults to 10.

        timeout (``float``, *optional*):
            Set how many seconds a request waits for its answer. Useful with a proxy or a slow connection.
            Defaults to 15 seconds.

        sleep_threshold (``int``, *optional*):
            Set a sleep threshold for flood wait exceptions happening globally in this client instance, below which any
            request that raises a flood wait will be automatically invoked again after sleeping for the required amount
            of time. Flood wait exceptions requiring higher waiting times will be raised.
            Defaults to 10 seconds.

        hide_password (``bool``, *optional*):
            Pass True to hide the password when typing it during the login.
            Defaults to False, because ``getpass`` (the library used) is known to be problematic in some
            terminal environments.

        max_concurrent_transmissions (``int``, *optional*):
            Set the maximum amount of concurrent transmissions (uploads & downloads).
            A value that is too high may result in network related issues.
            Defaults to 1.

        max_message_cache_size (``int``, *optional*):
            Set the maximum size of the message cache.
            Defaults to 1000.

        max_topic_cache_size (``int``, *optional*):
            Set the maximum size of the topic cache.
            Defaults to 1000.

        max_listeners (``int``, *optional*):
            Set the maximum number of concurrent listeners. The ceiling is shared
            by every client on the event loop, so fifteen clients do not get
            fifteen times the budget. Defaults to ``WZGRAM_MAX_LISTENERS`` (1000).

        listener_timeout (``float``, *optional*):
            Default timeout, in seconds, for :meth:`~pyrogram.Client.listen`.
            Pass None to wait forever by default. Defaults to 300.

        unallowed_click_alert (``bool``, *optional*):
            Answer callback queries coming from a user a listener did not expect.
            Defaults to True.

        unallowed_click_alert_text (``str``, *optional*):
            Text shown by *unallowed_click_alert*.

        storage_engine (:obj:`~pyrogram.storage.Storage`, *optional*):
            Where to keep the session. Defaults to a SQLite file named after the client.
            Pass :obj:`~pyrogram.storage.MongoStorage` or :obj:`~pyrogram.storage.RedisStorage`
            to keep it in a database, :obj:`~pyrogram.storage.HybridStorage` to put a local
            cache in front of one, or your own :obj:`~pyrogram.storage.Storage` subclass.
            An explicit engine takes precedence over *session_string*, which is loaded into
            it rather than replacing it.

        client_platform (:obj:`~pyrogram.enums.ClientPlatform`, *optional*):
            The platform where this client is running.
            Defaults to 'other'

        link_preview_options (:obj:`~pyrogram.types.LinkPreviewOptions`, *optional*):
            Global link preview options for the client.

        fetch_replies (``bool``, *optional*):
            Pass True to automatically fetch replies for messages.
            Defaults to True.

        fetch_topics (``bool``, *optional*):
            Pass True to automatically fetch forum topics.
            Defaults to True.

        fetch_stories (``bool``, *optional*):
            Pass True to automatically fetch stories if they are missing.
            Defaults to True.

        fetch_stickers (``bool``, *optional*):
            Pass True to automatically fetch names of sticker sets.
            Defaults to True.

        loop (:py:class:`asyncio.AbstractEventLoop`, *optional*):
            Event loop.

        init_connection_params (``dict``, *optional*):
            Additional initConnection parameters.
            For now, only the tz_offset field is supported, for specifying timezone offset in seconds.

        rate_limits (``dict``, *optional*):
            Rate limits for different categories of API calls. Each category can have "rate" (calls/sec) and
            "burst" (max burst). Available categories: "message", "media", "query", "admin", "bulk", "account",
            "global". Example: ``{"message": {"rate": 20, "burst": 30}}``.
            Passing any value (even an empty dict) enables the client-side rate limiter with the given limits
            (or the built-in per-category defaults, 20 msg/s, 5 media/s, etc.). The limiter is **disabled by
            default**; leave this ``None`` to match upstream Pyrogram behaviour and send without client-side
            throttling, letting Telegram's server-side FloodWait handling (see *sleep_threshold*) manage the pace.

        auto_no_updates (``bool``, *optional*):
            Pass True to automatically wrap read-only and non-critical API calls with InvokeWithoutUpdates,
            reducing server-side update traffic and flood pressure.
            Defaults to True.
    """

    APP_VERSION = f"wzgram {__version__}"
    DEVICE_MODEL = f"{platform.python_implementation()} {platform.python_version()}"
    SYSTEM_VERSION = f"{platform.system()} {platform.release()}"

    LANG_PACK = ""
    LANG_CODE = "en"
    SYSTEM_LANG_CODE = "en"

    PARENT_DIR = Path(sys.argv[0]).parent

    INVITE_LINK_RE = re.compile(r"^(?:https?://)?(?:www\.)?(?:t(?:elegram)?\.(?:org|me|dog)/(?:joinchat/|\+))([\w-]+)$")
    UPGRADED_GIFT_RE = re.compile(r"^(?:https?://)?(?:www\.)?(?:t(?:elegram)?\.(?:org|me|dog)/(?:nft/|\+))([\w-]+)$")
    CHATLIST_INVITE_RE = re.compile(r"^(?:https?://)?(?:www\.)?(?:t(?:elegram)?\.(?:org|me|dog)/(?:addlist/|\+))([\w-]+)$")
    SAVED_GIFT_RE = re.compile(r"^(-\d+)_(\d+)$")
    CHANNEL_MESSAGE_LINK_RE = re.compile(r"^(?:https?://)?(?:www\.)?(?:t(?:elegram)?\.(?:org|me|dog)/(?:c/)?)([\w]+)(?:.+)?$")
    def _default_workers() -> int:
        override = os.environ.get("WZGRAM_WORKERS")

        if override:
            try:
                return max(1, int(override))
            except ValueError:
                pass

        return min(32, (os.cpu_count() or 0) + 4)

    WORKERS = _default_workers()
    WORKDIR = PARENT_DIR

    # Interval of seconds in which the updates watchdog will kick in
    UPDATES_WATCHDOG_INTERVAL = 15 * 60

    MEDIA_SESSION_IDLE_TIMEOUT = int(os.environ.get("WZGRAM_MEDIA_SESSION_IDLE_TIMEOUT", 300))
    MEDIA_SESSION_REAP_INTERVAL = 60

    MAX_READ_AHEAD_CHUNKS = int(os.environ.get("WZGRAM_MAX_READ_AHEAD", 64))

    DOWNLOAD_POOL_SIZE = 4  # fallback default
    MEDIA_POOL_CAP = 16
    MAX_CONCURRENT_TRANSMISSIONS = 16
    MAX_MESSAGE_CACHE_SIZE = 1000
    MAX_TOPIC_CACHE_SIZE = 1000
    MAX_BUSINESS_CONNECTIONS = 512
    LISTENER_TIMEOUT = 300
    UNALLOWED_CLICK_ALERT_TEXT = "You are not expected to click this button."

    mimetypes = MimeTypes()
    mimetypes.readfp(StringIO(mime_types))

    def __init__(
        self,
        name: str,
        api_id: Optional[Union[int, str]] = None,
        api_hash: Optional[str] = None,
        app_version: str = APP_VERSION,
        device_model: str = DEVICE_MODEL,
        system_version: str = SYSTEM_VERSION,
        lang_pack: str = LANG_PACK,
        lang_code: str = LANG_CODE,
        system_lang_code: str = SYSTEM_LANG_CODE,
        ipv6: Optional[bool] = False,
        proxy: Optional[Union[str, ProxyDict, Proxy]] = None,
        test_mode: Optional[bool] = False,
        bot_token: Optional[str] = None,
        session_string: Optional[str] = None,
        in_memory: Optional[bool] = None,
        phone_number: Optional[str] = None,
        phone_code: Optional[str] = None,
        password: Optional[str] = None,
        workers: int = WORKERS,
        workdir: Union[str, Path] = WORKDIR,
        plugins: Optional[dict] = None,
        parse_mode: "enums.ParseMode" = enums.ParseMode.DEFAULT,
        no_updates: Optional[bool] = None,
        skip_updates: Optional[bool] = True,
        takeout: Optional[bool] = None,
        retries: int = Session.MAX_RETRIES,
        timeout: float = Session.WAIT_TIMEOUT,
        sleep_threshold: int = Session.SLEEP_THRESHOLD,
        hide_password: Optional[bool] = False,
        max_concurrent_transmissions: int = MAX_CONCURRENT_TRANSMISSIONS,
        max_message_cache_size: int = MAX_MESSAGE_CACHE_SIZE,
        max_topic_cache_size: int = MAX_TOPIC_CACHE_SIZE,
        max_listeners: Optional[int] = None,
        listener_timeout: Optional[float] = LISTENER_TIMEOUT,
        unallowed_click_alert: bool = True,
        unallowed_click_alert_text: str = UNALLOWED_CLICK_ALERT_TEXT,
        storage_engine: Optional[Storage] = None,
        client_platform: "enums.ClientPlatform" = enums.ClientPlatform.OTHER,
        link_preview_options: Optional[LinkPreviewOptions] = None,
        fetch_replies: Optional[bool] = True,
        fetch_topics: Optional[bool] = True,
        fetch_stories: Optional[bool] = True,
        fetch_stickers: Optional[bool] = True,
        init_connection_params: Optional[dict] = None,
        connection_factory: Type[Connection] = Connection,
        protocol_factory: Type[TCP] = TCPAbridged,
        loop: Optional[asyncio.AbstractEventLoop] = None,
        rate_limits: Optional[dict] = None,
        auto_no_updates: Optional[bool] = True
    ):
        super().__init__()

        self.name = name
        self.api_id = int(api_id) if api_id else None
        self.api_hash = api_hash
        self.app_version = app_version
        self.device_model = device_model
        self.system_version = system_version
        self.lang_pack = lang_pack.lower()
        self.lang_code = lang_code.lower()
        self.system_lang_code = system_lang_code.lower()

        self.ipv6 = ipv6
        self.proxy = proxy
        self.test_mode = test_mode
        self.bot_token = bot_token
        self.session_string = session_string
        self.in_memory = in_memory
        self.phone_number = phone_number
        self.phone_code = phone_code
        self.password = password
        self.workers = workers
        self.workdir = Path(workdir)
        self.plugins = plugins
        self.parse_mode = parse_mode
        self.no_updates = no_updates
        self.skip_updates = skip_updates
        self.takeout = takeout
        self.retries = retries
        self.timeout = timeout
        self.sleep_threshold = sleep_threshold
        self.hide_password = hide_password
        self.max_concurrent_transmissions = max_concurrent_transmissions
        self.max_message_cache_size = max_message_cache_size
        self.max_listeners = max_listeners
        self.listener_timeout = listener_timeout
        self.unallowed_click_alert = unallowed_click_alert
        self.unallowed_click_alert_text = unallowed_click_alert_text
        self.max_topic_cache_size = max_topic_cache_size
        self.client_platform = client_platform
        self.link_preview_options = link_preview_options
        self.fetch_replies = fetch_replies
        self.fetch_topics = fetch_topics
        self.fetch_stories = fetch_stories
        self.fetch_stickers = fetch_stickers
        self.init_connection_params = init_connection_params
        self.connection_factory = connection_factory
        self.protocol_factory = protocol_factory

        from pyrogram.methods.rate_limiter import RateLimiter
        self.rate_limiter = RateLimiter(rate_limits) if rate_limits is not None else None
        self.auto_no_updates = auto_no_updates

        self.executor = get_handler_executor()
        self.crypto_executor = get_crypto_executor()

        self.storage: Storage

        if isinstance(storage_engine, Storage):
            # An explicit engine wins over session_string and in_memory: those
            # used to be checked first and silently replaced it with SQLite.
            # A session string is loaded *into* it instead, which every engine
            # can do now that load_session_string lives on the base class.
            self.storage = storage_engine

            if self.session_string:
                self.storage.session_string = self.session_string
        elif self.session_string:
            self.storage = SQLiteStorage(
                self.name,
                workdir=self.workdir,
                session_string=self.session_string,
                in_memory=True
            )
        elif self.in_memory:
            self.storage = SQLiteStorage(self.name, workdir=self.workdir, in_memory=True)
        else:
            self.storage = SQLiteStorage(self.name, workdir=self.workdir)

        self.listeners = ListenerRegistry(self)

        self.dispatcher: Dispatcher = Dispatcher(self)

        self.rnd_id = MsgId

        self.parser: Parser = Parser(self)

        self.session: Optional[Session] = None

        self.business_connections: "OrderedDict[str, int]" = OrderedDict()

        self.sessions = {}
        self.media_sessions = {}
        self.media_session_pools = {}
        self._media_pool_demand = {}
        self._media_pool_users = {}
        self._session_locks = {}
        self._media_sessions_locks = {}

        self.save_file_semaphore = asyncio.Semaphore(self.max_concurrent_transmissions)
        self.get_file_semaphore = asyncio.Semaphore(self.max_concurrent_transmissions)

        self._session_creation_gate = asyncio.Semaphore(4)
        self._transfer_shared = {}

        self._app_config: Optional["raw.base.help.AppConfig"] = None

        self.is_connected = None
        self.is_initialized = None

        self.takeout_id = None

        self.start_handler = None
        self.stop_handler = None
        self.connect_handler = None
        self.disconnect_handler = None

        self.me: Optional[User] = None

        self.message_cache = Cache(self.max_message_cache_size)
        self.topic_cache = Cache(self.max_topic_cache_size)

        # Sometimes, for some reason, the server will stop sending updates and will only respond to pings.
        # This watchdog will invoke updates.GetState in order to wake up the server and enable it sending updates again
        # after some idle time has been detected.
        self.updates_watchdog_task = None
        self.updates_watchdog_event = asyncio.Event()
        self.last_update_time = datetime.now()
        self._last_update_monotonic = time.monotonic()
        self._state_marks = {}
        self._recovering = set()

        self.media_pool_reaper_task = None
        self.media_pool_reaper_event = asyncio.Event()

        self._primitives_loop: Optional[asyncio.AbstractEventLoop] = None

        if isinstance(loop, asyncio.AbstractEventLoop):
            self.loop = loop
        else:
            self.loop = None

        self.__config: "raw.types.Config" = None

    @property
    def proxy(self) -> Optional[Proxy]:
        return self._proxy

    @proxy.setter
    def proxy(self, value: Optional[Union[str, ProxyDict, Proxy]]) -> None:
        self._proxy = normalize_proxy(value)

    @property
    def read_ahead_slots(self) -> asyncio.Semaphore:
        return transfer_budget(self.MAX_READ_AHEAD_CHUNKS)

    @property
    def loop(self) -> asyncio.AbstractEventLoop:
        if self._loop and self._loop.is_running():
            return self._loop
        try:
            self._loop = asyncio.get_running_loop()
        except RuntimeError:
            # asyncio.run() closes its loop on the way out, and a client that ran
            # there must not hand that loop to the next run()
            if self._loop is None or self._loop.is_closed():
                self._loop = asyncio.new_event_loop()
                asyncio.set_event_loop(self._loop)
        return self._loop

    @loop.setter
    def loop(self, value: asyncio.AbstractEventLoop):
        self._loop = value

    def _rebuild_loop_bound_state(self) -> None:
        """Give the asyncio primitives the client keeps a fresh start on a new loop.

        A lock, event or semaphore binds to the first loop that waits on it and
        refuses every other one, so a client stopped on one ``asyncio.run`` and
        started on the next died with "bound to a different event loop". Called
        on every connect, on the loop the client is about to run on, and on every
        update batch, so a client started on one loop and used on the next has
        its updates follow it there: the handler workers, the updates watchdog and
        the media pool reaper of a started client are dropped on the loop they
        were started on, without being awaited across loops, and started anew on
        this one. The first connect and a reconnect or update on the same loop
        keep everything as is: nothing built in ``__init__`` is bound until it is
        first waited on.
        """
        loop = asyncio.get_running_loop()
        previous, self._primitives_loop = self._primitives_loop, loop

        if previous is None or previous is loop:
            return

        self.save_file_semaphore = asyncio.Semaphore(self.max_concurrent_transmissions)
        self.get_file_semaphore = asyncio.Semaphore(self.max_concurrent_transmissions)
        self._session_creation_gate = asyncio.Semaphore(4)
        self._session_locks = {}
        self._media_sessions_locks = {}
        # the pacers keep what they learned and rebind their own lock; the shared
        # download cap is a plain semaphore and starts over
        self._transfer_shared.pop("download_in_flight", None)

        self.updates_watchdog_event = asyncio.Event()
        self.media_pool_reaper_event = asyncio.Event()

        self.dispatcher._rebuild_loop_bound_state()
        self.listeners._rebuild_loop_bound_state()

        if self.is_initialized:
            self._move_background_tasks()

    def _move_background_tasks(self) -> None:
        """Start the watchdog and reaper of a started client on the running loop.

        Whatever ran on the previous loop is cancelled there, or is gone already if
        ``asyncio.run`` closed it. Gaps opened while nobody read the old connection
        are recovered here when the client recovers on its own.
        """
        for name, worker in (
            ("updates_watchdog_task", self.updates_watchdog),
            ("media_pool_reaper_task", self.media_pool_reaper),
        ):
            task = getattr(self, name)

            if task is not None and utils.left_on_another_loop(task):
                setattr(self, name, asyncio.create_task(worker()))

        if not self.no_updates and not self.skip_updates:
            utils.run_in_background(self._recover_gaps_after_loop_change())

    def _follow_running_loop(self) -> None:
        """Bring a started client over to the running loop before any request is made on it.

        Its handler workers and background tasks start here, and ``updates.GetState``
        is sent from here in the background: the main session reconnects on this
        loop to send it, the same way any request moves it, and the server starts
        sending updates to the new connection. A client that is not started,
        already runs on this loop, or runs on a loop that is still running (one
        kept in another thread and driven with ``run_coroutine_threadsafe``) is
        left as is.
        """
        previous = self._primitives_loop

        if not self.is_initialized or previous is asyncio.get_running_loop():
            return

        if previous is not None and previous.is_running():
            return

        self._rebuild_loop_bound_state()
        utils.run_in_background(self._resume_updates_after_loop_change())

    async def _resume_updates_after_loop_change(self) -> None:
        try:
            await self.invoke(raw.functions.updates.GetState())
        except Exception:
            log.exception("[%s] Could not resume updates on the new event loop", self.name)

    async def _recover_gaps_after_loop_change(self) -> None:
        try:
            await self.recover_gaps()
        except Exception:
            log.exception("[%s] Gap recovery on the new event loop failed", self.name)

    async def __aenter__(self):
        return await self.start()

    async def __aexit__(self, *args):
        try:
            await self.stop()
        except ConnectionError:
            pass

    async def updates_watchdog(self):
        while True:
            try:
                await asyncio.wait_for(self.updates_watchdog_event.wait(), self.UPDATES_WATCHDOG_INTERVAL)
            except asyncio.TimeoutError:
                pass
            else:
                break

            idle = time.monotonic() - self._last_update_monotonic

            if idle > self.UPDATES_WATCHDOG_INTERVAL:
                try:
                    await self.invoke(raw.functions.updates.GetState())

                    if not self.skip_updates:
                        await self.recover_gaps()
                except Exception:
                    log.exception("Updates watchdog poll failed")

    async def media_pool_reaper(self):
        """Close media sessions that have gone idle since their transfer ended."""
        while True:
            try:
                await asyncio.wait_for(
                    self.media_pool_reaper_event.wait(),
                    self.MEDIA_SESSION_REAP_INTERVAL
                )
            except asyncio.TimeoutError:
                pass
            else:
                break

            try:
                await self.reap_media_sessions()
            except Exception:
                log.exception("Media session reaper failed")

    async def reap_media_sessions(self, idle_timeout: Optional[int] = None) -> int:
        """Stop pooled and per-DC sessions unused for longer than *idle_timeout* seconds; the main session is never stopped."""
        if idle_timeout is None:
            idle_timeout = self.MEDIA_SESSION_IDLE_TIMEOUT

        now = time.monotonic()
        reaped = 0

        for dc_id in list(self.media_session_pools):
            lock = self._media_sessions_locks.setdefault(dc_id, asyncio.Lock())

            async with lock:
                if self._media_pool_users.get(dc_id) and (
                    getattr(self.me, "is_bot", False) or not getattr(self.me, "is_premium", False)
                ):
                    continue

                pool = self.media_session_pools.get(dc_id) or []
                keep = []

                for session in pool:
                    if session.results or now - session.last_used < idle_timeout:
                        keep.append(session)
                        continue

                    try:
                        await session.stop()
                    except Exception:
                        log.exception("Error stopping idle media session")

                    reaped += 1

                if keep:
                    self.media_session_pools[dc_id] = keep
                else:
                    self.media_session_pools.pop(dc_id, None)

        for sessions, is_media in ((self.media_sessions, True), (self.sessions, False)):
            for dc_id, session in list(sessions.items()):
                if session is self.session:
                    continue

                lock = self._session_locks.setdefault((dc_id, is_media), asyncio.Lock())

                async with lock:
                    if (
                        sessions.get(dc_id) is not session
                        or session.results
                        or now - session.last_used < idle_timeout
                    ):
                        continue

                    sessions.pop(dc_id, None)

                    try:
                        await session.stop()
                    except Exception:
                        log.exception("Error stopping idle media session")

                    reaped += 1

        if reaped:
            log.info("Reaped %s idle media session(s)", reaped)

        return reaped

    async def authorize(self) -> User:
        if self.bot_token:
            return await self.sign_in_bot(self.bot_token)

        print(rf"$$\      $$\            $$$$$$\                                   ")
        print(rf"$$ | $\  $$ |          $$  __$$\                                  ")
        print(rf"$$ |$$$\ $$ |$$$$$$$$\ $$ /  \__| $$$$$$\  $$$$$$\  $$$$$$\$$$$\  ")
        print(rf"$$ $$ $$\$$ |\____$$  |$$ |$$$$\ $$  __$$\ \____$$\ $$  _$$  _$$\ ")
        print(rf"$$$$  _$$$$ |  $$$$ _/ $$ |\_$$ |$$ |  \__|$$$$$$$ |$$ / $$ / $$ |")
        print(rf"$$$  / \$$$ | $$  _/   $$ |  $$ |$$ |     $$  __$$ |$$ | $$ | $$ |")
        print(rf"$$  /   \$$ |$$$$$$$$\ \$$$$$$  |$$ |     \$$$$$$$ |$$ | $$ | $$ |")
        print(rf"\__/     \__|\________| \______/ \__|      \_______|\__| \__| \__|")
        print(f"  wzgram v{__version__}")
        print()

        while True:
            try:
                if not self.phone_number:
                    while True:
                        value = await ainput("Enter phone number or bot token: ")

                        if not value:
                            continue

                        confirm = await ainput(f'Is "{value}" correct? (y/N): ')

                        if confirm.lower() == "y":
                            break

                    if ":" in value:
                        self.bot_token = value
                        return await self.sign_in_bot(value)
                    else:
                        self.phone_number = value

                sent_code = await self.send_phone_number_code(self.phone_number)
            except BadRequest as e:
                print(e.MESSAGE)
                self.phone_number = None
                self.bot_token = None
            else:
                break

        if sent_code.type == enums.SentCodeType.SETUP_EMAIL_REQUIRED:
            print("Setup email required for authorization")

            while True:
                try:
                    while True:
                        email = await ainput("Enter email: ")

                        if not email:
                            continue

                        confirm = await ainput(f'Is "{email}" correct? (y/N): ')

                        if confirm.lower() == "y":
                            break

                    await self.invoke(
                        raw.functions.account.SendVerifyEmailCode(
                            purpose=raw.types.EmailVerifyPurposeLoginSetup(
                                phone_number=self.phone_number,
                                phone_code_hash=sent_code.phone_code_hash,
                            ),
                            email=email,
                        )
                    )

                    email_code = await ainput("Enter confirmation code: ")

                    email_sent_code = await self.invoke(
                        raw.functions.account.VerifyEmail(
                            purpose=raw.types.EmailVerifyPurposeLoginSetup(
                                phone_number=self.phone_number,
                                phone_code_hash=sent_code.phone_code_hash,
                            ),
                            verification=raw.types.EmailVerificationCode(code=email_code),
                        )
                    )

                    if isinstance(email_sent_code, raw.types.account.EmailVerifiedLogin):
                        if isinstance(email_sent_code.sent_code, raw.types.auth.SentCodePaymentRequired):
                            # TODO: Call raw.functions.auth.CheckPaidAuth (requires premium payment support)
                            raise Unauthorized(
                                f"You need to pay {email_sent_code.sent_code.amount}{email_sent_code.sent_code.currency} or purchase premium to continue authorization "
                                "process, which is currently not supported by wzgram."
                            )
                except BadRequest as e:
                    print(e.MESSAGE)
                else:
                    break
        else:
            sent_code_descriptions = {
                enums.SentCodeType.APP: "Telegram app",
                enums.SentCodeType.SMS: "SMS",
                enums.SentCodeType.CALL: "phone call",
                enums.SentCodeType.FLASH_CALL: "phone flash call",
                enums.SentCodeType.FRAGMENT_SMS: "Fragment",
                enums.SentCodeType.EMAIL_CODE: "email code"
            }

            print(f"The confirmation code has been sent via {sent_code_descriptions.get(sent_code.type, sent_code.type)}")

        while True:
            if not self.phone_code:
                self.phone_code = await ainput("Enter confirmation code: ")

            try:
                signed_in = await self.sign_in(self.phone_number, sent_code.phone_code_hash, self.phone_code)
            except BadRequest as e:
                print(e.MESSAGE)
                self.phone_code = None
            except SessionPasswordNeeded as e:
                print(e.MESSAGE)

                while True:
                    print("Password hint: {}".format(await self.get_password_hint()))

                    if not self.password:
                        self.password = await ainput("Enter 2FA password (empty to recover): ", hide=self.hide_password)

                    try:
                        if not self.password:
                            confirm = await ainput("Confirm password recovery (y/N): ")

                            if confirm.lower() == "y":
                                email_pattern = await self.send_recovery_code()
                                print(f"The recovery code has been sent to {email_pattern}")

                                while True:
                                    recovery_code = await ainput("Enter recovery code: ")

                                    try:
                                        return await self.recover_password(recovery_code)
                                    except BadRequest as e:
                                        print(e.MESSAGE)
                                    except Exception as e:
                                        log.exception(e)
                                        raise
                            else:
                                self.password = None
                                self.phone_code = None
                        else:
                            return await self.check_password(self.password)
                    except BadRequest as e:
                        print(e.MESSAGE)
                        self.password = None
            else:
                break

        if isinstance(signed_in, User):
            return signed_in

        while True:
            first_name = await ainput("Enter first name: ")
            last_name = await ainput("Enter last name (empty to skip): ")

            try:
                signed_up = await self.sign_up(
                    self.phone_number,
                    sent_code.phone_code_hash,
                    first_name,
                    last_name
                )
            except BadRequest as e:
                print(e.MESSAGE)
            else:
                break

        if isinstance(signed_in, TermsOfService):
            print("\n" + signed_in.text + "\n")
            await self.accept_terms_of_service(signed_in.id)

        return signed_up

    async def authorize_qr(self, except_ids: Optional[List[int]] = None) -> "User":
        from qrcode import QRCode

        qr_login = QRLogin(self, except_ids)
        await qr_login.recreate()

        qr = QRCode(version=1)

        while True:
            try:
                print(
                    "\x1b[2J\n"
                    f"Welcome to wzgram (version {__version__})\n"
                    "wzgram is free software and comes with ABSOLUTELY NO WARRANTY. Licensed\n"
                    f"under the terms of the {__license__}.\n"
                    "Scan the QR code below to login\n"
                    "Settings -> Privacy and Security -> Active Sessions -> Scan QR Code.",
                    flush=True
                )

                qr.clear()
                qr.add_data(qr_login.url)
                qr.print_ascii(tty=True)
                log.info("Waiting for QR code being scanned.")

                signed_in = await qr_login.wait()

                if signed_in:
                    log.info(f"Logged in successfully as {signed_in.full_name}")
                    return signed_in
            except asyncio.TimeoutError:
                log.info("Recreating QR code.")
                await qr_login.recreate()
            except AuthTokenExpired:
                log.info("Auth token expired. Recreating QR code.")
                await qr_login.recreate()
            except SessionPasswordNeeded as e:
                print(e.MESSAGE)

                while True:
                    print("Password hint: {}".format(await self.get_password_hint()))

                    if not self.password:
                        self.password = await ainput("Enter 2FA password (empty to recover): ", hide=self.hide_password)

                    try:
                        if not self.password:
                            confirm = await ainput("Confirm password recovery (y/N): ")

                            if confirm.lower() == "y":
                                email_pattern = await self.send_recovery_code()
                                print(f"The recovery code has been sent to {email_pattern}")

                                while True:
                                    recovery_code = await ainput("Enter recovery code: ")

                                    try:
                                        return await self.recover_password(recovery_code)
                                    except BadRequest as e:
                                        print(e.MESSAGE)
                                    except Exception as e:
                                        log.exception(e)
                                        raise
                            else:
                                self.password = None
                        else:
                            return await self.check_password(self.password)
                    except BadRequest as e:
                        print(e.MESSAGE)
                        self.password = None
            else:
                break

    def set_parse_mode(self, parse_mode: Optional["enums.ParseMode"]):
        """Set the parse mode to be used globally by the client.

        When setting the parse mode with this method, all other methods having a *parse_mode* parameter will follow the
        global value by default.

        Parameters:
            parse_mode (:obj:`~pyrogram.enums.ParseMode`):
                By default, texts are parsed using both Markdown and HTML styles.
                You can combine both syntaxes together.

        Example:
            .. code-block:: python

                from wzgram import enums

                # Default combined mode: Markdown + HTML
                await app.send_message("me", "1. **markdown** and <i>html</i>")

                # Force Markdown-only, HTML is disabled
                app.set_parse_mode(enums.ParseMode.MARKDOWN)
                await app.send_message("me", "2. **markdown** and <i>html</i>")

                # Force HTML-only, Markdown is disabled
                app.set_parse_mode(enums.ParseMode.HTML)
                await app.send_message("me", "3. **markdown** and <i>html</i>")

                # Disable the parser completely
                app.set_parse_mode(enums.ParseMode.DISABLED)
                await app.send_message("me", "4. **markdown** and <i>html</i>")

                # Bring back the default combined mode
                app.set_parse_mode(enums.ParseMode.DEFAULT)
                await app.send_message("me", "5. **markdown** and <i>html</i>")
        """

        self.parse_mode = parse_mode

    async def fetch_peers(
        self,
        peers: List[Union[raw.types.User, raw.types.Chat, raw.types.Channel, raw.types.Community]]
    ) -> bool:
        is_min = False
        parsed_peers = []
        parsed_usernames = []

        for peer in peers:
            if getattr(peer, "min", False):
                is_min = True
                continue

            usernames = []
            phone_number = None

            if isinstance(peer, raw.types.User):
                peer_id = peer.id
                access_hash = peer.access_hash
                phone_number = peer.phone
                peer_type = "bot" if peer.bot else "user"

                if peer.username:
                    usernames.append(peer.username.lower())
                elif peer.usernames:
                    usernames.extend(username.username.lower() for username in peer.usernames)
            elif isinstance(peer, (raw.types.Chat, raw.types.ChatForbidden)):
                peer_id = -peer.id
                access_hash = 0
                peer_type = "group"
            elif isinstance(peer, raw.types.Channel):
                peer_id = utils.get_channel_id(peer.id)
                access_hash = peer.access_hash
                peer_type = "direct" if peer.monoforum else "channel" if peer.broadcast else "forum" if peer.forum else "supergroup"

                if peer.username:
                    usernames.append(peer.username.lower())
                elif peer.usernames:
                    usernames.extend(username.username.lower() for username in peer.usernames)
            elif isinstance(peer, raw.types.ChannelForbidden):
                peer_id = utils.get_channel_id(peer.id)
                access_hash = peer.access_hash
                peer_type = "channel" if peer.broadcast else "supergroup"
            elif isinstance(peer, (raw.types.Community, raw.types.CommunityForbidden)):
                if peer.access_hash is None:
                    continue

                peer_id = utils.get_channel_id(peer.id)
                access_hash = peer.access_hash
                peer_type = "community"
            else:
                continue

            parsed_peers.append((peer_id, access_hash, peer_type, phone_number))

            if usernames:
                parsed_usernames.append((peer_id, usernames))

        await self.storage.update_peers(parsed_peers)

        if parsed_usernames:
            await self.storage.update_usernames(parsed_usernames)

        return is_min

    async def _save_update_state(self, state):
        if isinstance(state, int):
            self._state_marks.pop(state, None)
            await self.storage.update_state(state)
            return

        state_id, pts, qts = state[:3]
        known_pts, known_qts = self._state_marks.get(state_id, (None, None))

        if pts is not None and known_pts is not None and pts < known_pts:
            pts = None

        if qts is not None and known_qts is not None and qts < known_qts:
            qts = None

        if pts is None and qts is None and (state[1] is not None or state[2] is not None):
            return

        self._state_marks[state_id] = (
            known_pts if pts is None else pts,
            known_qts if qts is None else qts,
        )

        await self.storage.update_state((state_id, pts, qts) + tuple(state[3:]))

    async def handle_updates(self, updates):
        # the session moves itself to the loop it is called on; its updates then
        # arrive here first and the workers that dispatch them have to follow
        self._rebuild_loop_bound_state()

        # the datetime is what callers read; the watchdog measures a duration and
        # a host clock that steps backwards must not stall it for the step
        self.last_update_time = datetime.now()
        self._last_update_monotonic = time.monotonic()

        if isinstance(updates, (raw.types.Updates, raw.types.UpdatesCombined)):
            is_min = any((
                await self.fetch_peers(updates.users),
                await self.fetch_peers(updates.chats),
            ))

            users = {u.id: u for u in updates.users}
            chats = {c.id: c for c in updates.chats}

            # one write per peer per batch rather than per update: each costs a
            # thread hand-off into aiosqlite, and only the highest pts matters
            pending_states = {}
            too_long = {}

            for update in updates.updates:
                channel_id = getattr(
                    getattr(
                        getattr(
                            update, "message", None
                        ), "peer_id", None
                    ), "channel_id", None
                ) or getattr(update, "channel_id", None)

                pts = getattr(update, "pts", None)
                pts_count = getattr(update, "pts_count", None)
                qts = getattr(update, "qts", None)

                if isinstance(update, raw.types.UpdateChannelTooLong):
                    too_long[utils.get_channel_id(channel_id)] = pts
                elif pts:
                    key = utils.get_channel_id(channel_id) if channel_id else 0
                    known = pending_states.get(key, (key, None, None, updates.date, updates.seq))

                    if known[1] is None or pts > known[1]:
                        pending_states[key] = (key, pts) + known[2:]

                if qts:
                    known = pending_states.get(0, (0, None, None, updates.date, updates.seq))

                    if known[2] is None or qts > known[2]:
                        pending_states[0] = known[:2] + (qts,) + known[3:]

                if isinstance(update, raw.types.UpdateNewChannelMessage) and is_min:
                    message = update.message

                    if not isinstance(message, raw.types.MessageEmpty):
                        try:
                            diff = await self.invoke(
                                raw.functions.updates.GetChannelDifference(
                                    channel=utils.input_peer_to_input_channel(
                                        await self.resolve_peer(utils.get_channel_id(channel_id))
                                    ),
                                    filter=raw.types.ChannelMessagesFilter(
                                        ranges=[raw.types.MessageRange(
                                            min_id=update.message.id,
                                            max_id=update.message.id
                                        )]
                                    ),
                                    pts=pts - pts_count,
                                    limit=pts,
                                    force=False
                                )
                            )
                        except (ChannelPrivate, PersistentTimestampOutdated, PersistentTimestampInvalid, TimeoutError):
                            pass
                        except (OSError, InternalServerError, ServiceUnavailable, FloodWait) as e:
                            # one failed lookup must not drop the rest of the batch
                            log.warning(
                                '[%s] Could not fetch the channel difference for %s: %s',
                                self.name, channel_id, e,
                            )
                        else:
                            if not isinstance(diff, raw.types.updates.ChannelDifferenceEmpty):
                                await self.fetch_peers(diff.users)
                                await self.fetch_peers(diff.chats)
                                users.update({u.id: u for u in diff.users})
                                chats.update({c.id: c for c in diff.chats})

                await self.dispatcher.enqueue_update(update, users, chats)

            for state in pending_states.values():
                await self._save_update_state(state)

            for key, pts in too_long.items():
                self._recover_too_long(key, pts)
        elif isinstance(updates, (raw.types.UpdateShortMessage, raw.types.UpdateShortChatMessage)):
            await self._save_update_state(
                (
                    0,
                    updates.pts,
                    None,
                    updates.date,
                    None
                )
            )

            try:
                diff = await self.invoke(
                    raw.functions.updates.GetDifference(
                        pts=updates.pts - updates.pts_count,
                        date=updates.date,
                        qts=-1
                    )
                )
            except (RPCError, OSError) as e:
                log.warning('[%s] Could not fetch the difference for a short message: %s', self.name, e)
                return

            if diff.new_messages:
                await self.dispatcher.enqueue_update(
                    raw.types.UpdateNewMessage(
                        message=diff.new_messages[0],
                        pts=updates.pts,
                        pts_count=updates.pts_count
                    ),
                    {u.id: u for u in diff.users},
                    {c.id: c for c in diff.chats}
                )
            else:
                if diff.other_updates:  # The other_updates list can be empty
                    await self.dispatcher.enqueue_update(diff.other_updates[0], {}, {})
        elif isinstance(updates, raw.types.UpdateShort):
            await self.dispatcher.enqueue_update(updates.update, {}, {})

            qts = getattr(updates.update, "qts", None)

            if qts:
                await self._save_update_state((0, None, qts, updates.date, None))
        elif isinstance(updates, raw.types.UpdatesTooLong):
            self._recover_too_long(0, None)

    def _recover_too_long(self, key, pts):
        if key in self._recovering:
            return

        known_pts = self._state_marks.get(key, (None, None))[0]

        if pts is not None and known_pts is not None and known_pts >= pts:
            return

        self._recovering.add(key)
        utils.run_in_background(self._recover_too_long_state(key, pts))

    async def _recover_too_long_state(self, key, pts):
        try:
            if key in self._state_marks:
                await self.recover_gaps(key)
            elif key == 0:
                state = await self.invoke(raw.functions.updates.GetState())
                await self._save_update_state((0, state.pts, state.qts, state.date, state.seq))
            elif pts is not None:
                await self._save_update_state((key, pts, None, None, None))
        except Exception:
            log.exception("Recovery after too long update failed for %s", key)
        finally:
            self._recovering.discard(key)

    async def load_session(self):
        self._rebuild_loop_bound_state()
        self._state_marks = {}
        await self.storage.open()

        session_empty = any([
            await self.storage.test_mode() is None,
            await self.storage.auth_key() is None,
            await self.storage.user_id() is None,
            await self.storage.is_bot() is None
        ])

        if session_empty:
            if not self.api_id or not self.api_hash:
                raise AttributeError("The API key is required for new authorizations. "
                                     "More info: https://wzgram.com/start/auth")

            await self.storage.api_id(self.api_id)

            await self.storage.dc_id(2)

            if self.test_mode:
                await self.storage.server_address("2001:67c:4e8:f002::e" if self.ipv6 else "149.154.167.40")
                await self.storage.port(80)
            else:
                await self.storage.server_address("2001:67c:4e8:f002::a" if self.ipv6 else "149.154.167.51")
                await self.storage.port(443)

            await self.storage.date(0)

            await self.storage.test_mode(self.test_mode)
            await self.storage.auth_key(
                await Auth(
                    self,
                    await self.storage.dc_id(),
                    await self.storage.test_mode()
                ).create()
            )
            await self.storage.user_id(None)
            await self.storage.is_bot(None)
        else:
            # Needed for migration from storage v2 to v3
            if not await self.storage.api_id():
                if self.api_id:
                    await self.storage.api_id(self.api_id)
                else:
                    while True:
                        try:
                            value = int(await ainput("Enter the api_id part of the API key: "))

                            if value <= 0:
                                print("Invalid value")
                                continue

                            confirm = await ainput(f'Is "{value}" correct? (y/N): ')

                            if confirm.lower() == "y":
                                await self.storage.api_id(value)
                                break
                        except EOFError:
                            raise AttributeError(
                                "This session predates the stored api_id and there is "
                                "no terminal to read one from. Pass api_id to Client()."
                            ) from None
                        except Exception as e:
                            print(e)

    def load_plugins(self):
        if self.plugins:
            plugins = self.plugins.copy()

            for option in ["include", "exclude"]:
                if plugins.get(option, []):
                    plugins[option] = [
                        (i.split()[0], i.split()[1:] or None)
                        for i in self.plugins[option]
                    ]
        else:
            return

        if plugins.get("enabled", True):
            root = plugins["root"]
            include = plugins.get("include", [])
            exclude = plugins.get("exclude", [])

            count = 0

            if not include:
                for path in sorted(Path(root.replace(".", "/")).rglob("*.py")):
                    module_path = '.'.join(path.parent.parts + (path.stem,))
                    module = import_module(module_path)

                    for name in list(vars(module)):
                        for handler, group in _plugin_handlers(getattr(module, name)) or ():
                            if not isinstance(group, int):
                                log.warning('[%s] [LOAD] Ignoring %s("%s") from "%s": the group must be an int, got %r',
                                            self.name, type(handler).__name__, name, module_path, group)
                                continue

                            self.add_handler(handler, group)

                            log.info('[{}] [LOAD] {}("{}") in group {} from "{}"'.format(
                                self.name, type(handler).__name__, name, group, module_path))

                            count += 1
            else:
                for path, handlers in include:
                    module_path = root + "." + path
                    warn_non_existent_functions = True

                    try:
                        module = import_module(module_path)
                    except ImportError:
                        log.warning('[%s] [LOAD] Ignoring non-existent module "%s"', self.name, module_path)
                        continue

                    if "__path__" in dir(module):
                        log.warning('[%s] [LOAD] Ignoring namespace "%s"', self.name, module_path)
                        continue

                    if handlers is None:
                        handlers = vars(module).keys()
                        warn_non_existent_functions = False

                    for name in list(handlers):
                        pairs = _plugin_handlers(getattr(module, name, None))

                        if pairs is None:
                            if warn_non_existent_functions:
                                log.warning('[{}] [LOAD] Ignoring non-existent function "{}" from "{}"'.format(
                                    self.name, name, module_path))
                            continue

                        for handler, group in pairs:
                            if not isinstance(group, int):
                                log.warning('[%s] [LOAD] Ignoring %s("%s") from "%s": the group must be an int, got %r',
                                            self.name, type(handler).__name__, name, module_path, group)
                                continue

                            self.add_handler(handler, group)

                            log.info('[{}] [LOAD] {}("{}") in group {} from "{}"'.format(
                                self.name, type(handler).__name__, name, group, module_path))

                            count += 1

            if exclude:
                for path, handlers in exclude:
                    module_path = root + "." + path
                    warn_non_existent_functions = True

                    try:
                        module = import_module(module_path)
                    except ImportError:
                        log.warning('[%s] [UNLOAD] Ignoring non-existent module "%s"', self.name, module_path)
                        continue

                    if "__path__" in dir(module):
                        log.warning('[%s] [UNLOAD] Ignoring namespace "%s"', self.name, module_path)
                        continue

                    if handlers is None:
                        handlers = vars(module).keys()
                        warn_non_existent_functions = False

                    for name in list(handlers):
                        pairs = _plugin_handlers(getattr(module, name, None))

                        if pairs is None:
                            if warn_non_existent_functions:
                                log.warning('[{}] [UNLOAD] Ignoring non-existent function "{}" from "{}"'.format(
                                    self.name, name, module_path))
                            continue

                        for handler, group in pairs:
                            if not isinstance(group, int):
                                continue

                            self.remove_handler(handler, group)

                            log.info('[{}] [UNLOAD] {}("{}") from group {} in "{}"'.format(
                                self.name, type(handler).__name__, name, group, module_path))

                            count -= 1

            if count > 0:
                log.info('[{}] Successfully loaded {} plugin{} from "{}"'.format(
                    self.name, count, "s" if count > 1 else "", root))
            else:
                log.warning('[%s] No plugin loaded from "%s"', self.name, root)

    async def handle_download(self, packet):
        file_id, directory, file_name, in_memory, file_size, progress, progress_args = packet

        loop = asyncio.get_running_loop()
        temp_file_path = os.path.abspath(re.sub("\\\\", "/", os.path.join(directory, file_name))) + ".temp"

        if in_memory:
            file = BytesIO()
        else:
            opening = loop.run_in_executor(
                self.executor, open_download_file, directory, temp_file_path, file_size
            )

            try:
                file = await asyncio.shield(opening)
            except asyncio.CancelledError:
                # the open goes on in its thread; whatever it opens is dropped there
                def discard_opened(done):
                    if not done.cancelled() and done.exception() is None:
                        self.executor.submit(discard_download_file, done.result(), temp_file_path)

                opening.add_done_callback(discard_opened)
                raise

        # the temp file is pre-sized, so its length says nothing about what
        # arrived: on disk get_file counts what it writes, in memory every
        # chunk is counted here
        written = [0]

        try:
            # closed here and not whenever the generator is collected: a write that
            # fails mid-download would otherwise keep the transfer slot and its
            # read-ahead running past the error
            async with contextlib.aclosing(
                self.get_file(
                    file_id, file_size, 0, 0, progress, progress_args,
                    _write_file=None if in_memory else file,
                    _written=None if in_memory else written,
                )
            ) as chunks:
                async for chunk in chunks:
                    if in_memory:
                        file.write(chunk)
                        written[0] += len(chunk)

            if 0 < file_size and written[0] < file_size:
                raise IncompleteDownload(file_size, written[0])
        except BaseException as e:
            if not in_memory:
                # shielded: a second cancellation must not leave the temp file behind
                await asyncio.shield(
                    loop.run_in_executor(self.executor, discard_download_file, file, temp_file_path)
                )

            if isinstance(e, pyrogram.StopTransmission):
                return None

            raise e
        else:
            if in_memory:
                file.name = file_name
                return file
            else:
                file_path = os.path.splitext(temp_file_path)[0]
                await loop.run_in_executor(
                    self.executor, finish_download_file, file, temp_file_path, file_path
                )
                return file_path

    async def get_file(
        self,
        file_id: FileId,
        file_size: int = 0,
        limit: int = 0,
        offset: int = 0,
        progress: Optional[Callable] = None,
        progress_args: tuple = (),
        _write_file: object = None,
        _written: Optional[List[int]] = None,
    ) -> AsyncGenerator[bytes, None]:
        async with self.get_file_semaphore:
            file_type = file_id.file_type

            if file_type == FileType.CHAT_PHOTO:
                if file_id.chat_id > 0:
                    peer = raw.types.InputPeerUser(
                        user_id=file_id.chat_id,
                        access_hash=file_id.chat_access_hash
                    )
                else:
                    if file_id.chat_access_hash == 0:
                        peer = raw.types.InputPeerChat(
                            chat_id=-file_id.chat_id
                        )
                    else:
                        peer = raw.types.InputPeerChannel(
                            channel_id=utils.get_channel_id(file_id.chat_id),
                            access_hash=file_id.chat_access_hash
                        )

                location = raw.types.InputPeerPhotoFileLocation(
                    peer=peer,
                    photo_id=file_id.media_id,
                    big=file_id.thumbnail_source in (
                        ThumbnailSource.CHAT_PHOTO_BIG,
                        ThumbnailSource.CHAT_PHOTO_BIG_LEGACY
                    )
                )
            elif file_type == FileType.PHOTO:
                location = raw.types.InputPhotoFileLocation(
                    id=file_id.media_id,
                    access_hash=file_id.access_hash,
                    file_reference=file_id.file_reference,
                    thumb_size=file_id.thumbnail_size
                )
            else:
                location = raw.types.InputDocumentFileLocation(
                    id=file_id.media_id,
                    access_hash=file_id.access_hash,
                    file_reference=file_id.file_reference,
                    thumb_size=file_id.thumbnail_size
                )

            current = 0
            total = abs(limit) or (1 << 31) - 1
            chunk_size = 1024 * 1024
            offset_bytes = abs(offset) * chunk_size
            _last_progress_time = 0.0
            _last_reported = -1

            async def _report(sent: int) -> None:
                nonlocal _last_reported

                if not progress:
                    return

                sent = min(sent, file_size) if file_size else sent

                if sent == _last_reported:
                    return

                _last_reported = sent

                func = functools.partial(
                    progress,
                    sent,
                    file_size,
                    *progress_args
                )

                try:
                    if inspect.iscoroutinefunction(progress):
                        await func()
                    else:
                        await asyncio.get_running_loop().run_in_executor(self.executor, func)
                except pyrogram.StopTransmission:
                    raise
                except Exception as e:
                    log.warning(f"Download progress callback error: {e}")

            dc_id = file_id.dc_id
            pool_lease = contextlib.AsyncExitStack()

            try:
                _is_bot = self.me.is_bot if hasattr(self.me, 'is_bot') else False
                _is_premium = self.me.is_premium if hasattr(self.me, 'is_premium') else False

                if _is_bot:
                    dl_pool_size = int(os.environ.get("WZGRAM_DL_POOL_BOT", 5))
                    dl_workers_per_session = int(os.environ.get("WZGRAM_DL_WORKERS_BOT", 3))
                    dl_rate = int(os.environ.get("WZGRAM_DL_RATE_BOT", 16))
                    dl_burst = int(os.environ.get("WZGRAM_DL_BURST_BOT", 8))
                elif _is_premium:
                    dl_pool_size = int(os.environ.get("WZGRAM_DL_POOL_PREMIUM", 6))
                    dl_workers_per_session = int(os.environ.get("WZGRAM_DL_WORKERS_PREMIUM", 4))
                    dl_rate = int(os.environ.get("WZGRAM_DL_RATE_PREMIUM", 150))
                    dl_burst = int(os.environ.get("WZGRAM_DL_BURST_PREMIUM", 35))
                else:
                    dl_pool_size = int(os.environ.get("WZGRAM_DL_POOL_USER", 5))
                    dl_workers_per_session = int(os.environ.get("WZGRAM_DL_WORKERS_USER", 3))
                    dl_rate = int(os.environ.get("WZGRAM_DL_RATE_USER", 8))
                    dl_burst = int(os.environ.get("WZGRAM_DL_BURST_USER", 8))

                total_chunks = math.ceil((file_size - offset_bytes) / chunk_size)
                pool_size = min(dl_pool_size, total_chunks)
                needs_pool = min(total, total_chunks) > 1
                _paced = _is_bot or not _is_premium
                if needs_pool:
                    if _paced:
                        pool_size = max(0, pool_size - self._media_pool_demand.get(dc_id, 0))
                    pool_task = await pool_lease.enter_async_context(
                        self._media_pool(dc_id, pool_size)
                    )

                session = await self.get_session(dc_id, is_media=True)

                _write_mode = _write_file is not None and file_size > 0
                _write_fd = _write_file.fileno() if _write_mode else -1
                data_ready = asyncio.Event()
                buffer_slots = ReadAhead(
                    self.read_ahead_slots,
                    max(ReadAhead.OWN_SLOTS, self.MAX_READ_AHEAD_CHUNKS // 4)
                    if _paced and not _write_mode else None,
                    ReadAhead.OWN_SLOTS if _paced else 0
                )
                received = {}
                work = asyncio.Queue()
                tasks = []
                _done_count = 0
                _total_chunks = 0
                _getfile_rate = self._transfer_shared.setdefault(
                    "download_pacer",
                    AdaptiveBucket(rate=dl_rate, ceiling=max(dl_rate, 150), burst=dl_burst)
                )
                _in_flight = self._transfer_shared.setdefault(
                    "download_in_flight",
                    asyncio.Semaphore(max(1, dl_pool_size * dl_workers_per_session))
                ) if _paced else contextlib.nullcontext()

                async def _worker(pool, at):
                    nonlocal _done_count
                    session = pool[at % len(pool)]
                    while True:
                        await buffer_slots.acquire()

                        try:
                            offset = work.get_nowait()
                        except asyncio.QueueEmpty:
                            buffer_slots.release()
                            return

                        try:
                            slept = 0.0
                            busy = 0
                            drops = 0
                            retries = 1

                            while True:
                                if _paced:
                                    await _getfile_rate.acquire()

                                try:
                                    async with _in_flight:
                                        r = await session.invoke(
                                            raw.functions.upload.GetFile(
                                                location=location,
                                                offset=offset,
                                                limit=chunk_size,
                                            ),
                                            retries=retries,
                                            timeout=Session.MEDIA_WAIT_TIMEOUT,
                                            sleep_threshold=0,
                                        )
                                    break
                                except (FloodWait, FloodPremiumWait) as e:
                                    amount = e.value

                                    if amount > 30 or slept + amount > 30 * Session.MAX_RETRIES:
                                        raise

                                    slept += amount
                                    _getfile_rate.on_flood()
                                    log.warning(
                                        '[%s] Waiting for %s seconds before continuing (required by "upload.GetFile")',
                                        self.name, amount,
                                    )
                                    await asyncio.sleep(amount)
                                except (InternalServerError, ServiceUnavailable) as e:
                                    amount = min(2 ** busy, 30)

                                    if slept + amount > 30 * Session.MAX_RETRIES:
                                        raise

                                    busy += 1

                                    if _paced:
                                        session = pool[(at + busy) % len(pool)]
                                    slept += amount
                                    _getfile_rate.on_flood()
                                    log.warning(
                                        '[%s] Retrying "upload.GetFile" in %s seconds due to: %s',
                                        self.name, amount, e,
                                    )
                                    await asyncio.sleep(amount)
                                except (OSError, TimeoutError):
                                    if not _paced:
                                        if retries > 1:
                                            raise

                                        retries = Session.MAX_RETRIES
                                        continue

                                    drops += 1

                                    if drops >= Session.MAX_RETRIES:
                                        raise

                                    retries = 2
                        except BaseException:
                            buffer_slots.release()
                            raise

                        _getfile_rate.on_success()
                        chunk_data = r.bytes
                        r = None

                        if _write_mode:
                            write_at(_write_fd, chunk_data, offset)
                            buffer_slots.release()

                            if _written is not None:
                                _written[0] += len(chunk_data)
                        else:
                            received[offset] = chunk_data

                        _done_count += 1
                        data_ready.set()

                        chunk_len = len(chunk_data)
                        chunk_data = None

                        if chunk_len < chunk_size:
                            return

                async def _launch(start):
                    nonlocal _total_chunks
                    chunks_needed = min(
                        total - 1,
                        math.ceil((file_size - start) / chunk_size),
                    )

                    if chunks_needed <= 0:
                        return []

                    pool = await pool_task

                    if _paced:
                        pool = pool[:dl_pool_size]

                    n_sessions = len(pool)

                    if not n_sessions:
                        return []

                    _total_chunks = chunks_needed

                    for i in range(chunks_needed):
                        work.put_nowait(start + i * chunk_size)

                    started = [
                        asyncio.ensure_future(_worker(pool, i))
                        for i in range(
                            min(dl_pool_size * dl_workers_per_session, chunks_needed)
                        )
                    ]

                    for t in started:
                        t.add_done_callback(lambda _: data_ready.set())

                    return started

                _prefetch = (
                    asyncio.ensure_future(_launch(offset_bytes + chunk_size))
                    if needs_pool and file_size > 0 and total > 1
                    else None
                )

                async def _drop_prefetch():
                    nonlocal _prefetch

                    if _prefetch is None:
                        return

                    pending, _prefetch = _prefetch, None
                    pending.cancel()
                    outcome = (await asyncio.gather(pending, return_exceptions=True))[0]
                    started = outcome if isinstance(outcome, list) else []

                    for t in started:
                        t.cancel()

                    if started:
                        await asyncio.gather(*started, return_exceptions=True)

                    buffer_slots.release_all()

                try:
                    r = await session.invoke(
                        raw.functions.upload.GetFile(
                            location=location,
                            offset=offset_bytes,
                            limit=chunk_size
                        ),
                        timeout=Session.MEDIA_WAIT_TIMEOUT,
                        sleep_threshold=30
                    )
                except BaseException:
                    await _drop_prefetch()
                    raise

                if isinstance(r, raw.types.upload.File):
                    first_chunk = r.bytes
                    r = None

                    try:
                        yield first_chunk
                        current += 1
                        offset_bytes += chunk_size
                        if _write_file is not None:
                            _write_file.seek(0)
                            _write_file.write(first_chunk)

                            if _written is not None:
                                _written[0] += len(first_chunk)

                        first_len = len(first_chunk)
                        first_chunk = None

                        await _report(offset_bytes)
                    except BaseException:
                        await _drop_prefetch()
                        raise

                    if not first_len or first_len < chunk_size or current >= total:
                        await _drop_prefetch()
                        return

                    # Sequential fallback when file size is unknown
                    if file_size <= 0:
                        while current < total:
                            r = await session.invoke(
                                raw.functions.upload.GetFile(
                                    location=location,
                                    offset=offset_bytes,
                                    limit=chunk_size,
                                ),
                                timeout=Session.MEDIA_WAIT_TIMEOUT,
                                sleep_threshold=30,
                            )
                            chunk = r.bytes
                            if not chunk:
                                return
                            yield chunk
                            if _write_file is not None:
                                _write_file.write(chunk)

                                if _written is not None:
                                    _written[0] += len(chunk)
                            current += 1
                            offset_bytes += chunk_size

                            await _report(offset_bytes)

                            if len(chunk) < chunk_size or current >= total:
                                return
                        return

                    if _prefetch is not None:
                        pending, _prefetch = _prefetch, None
                        tasks = await pending
                    else:
                        tasks = await _launch(offset_bytes)

                    _reported_count = -1

                    try:
                        while current < total:
                            if _write_mode:
                                if _done_count >= _total_chunks:
                                    await _report(offset_bytes + _done_count * chunk_size)
                                    return
                                for t in tasks:
                                    if t.done() and not t.cancelled():
                                        exc = t.exception()
                                        if exc is not None:
                                            raise exc
                                if all(t.done() for t in tasks):
                                    return
                                try:
                                    await asyncio.wait_for(data_ready.wait(), 0.5)
                                except asyncio.TimeoutError:
                                    pass
                                data_ready.clear()

                                if _done_count != _reported_count:
                                    _reported_count = _done_count
                                    await _report(offset_bytes + _done_count * chunk_size)

                                yield b""
                            else:
                                while offset_bytes not in received:
                                    for t in tasks:
                                        if t.done() and not t.cancelled():
                                            exc = t.exception()
                                            if exc is not None:
                                                raise exc
                                    if all(t.done() for t in tasks):
                                        return
                                    await data_ready.wait()
                                    data_ready.clear()

                                chunk = received.pop(offset_bytes)
                                buffer_slots.release()
                                yield chunk
                                current += 1
                                offset_bytes += chunk_size

                                await _report(offset_bytes)

                                if len(chunk) < chunk_size or current >= total:
                                    return
                    finally:
                        for t in tasks:
                            if not t.done():
                                t.cancel()
                        buffer_slots.release_all()

                elif isinstance(r, raw.types.upload.FileCdnRedirect):
                    await _drop_prefetch()

                    cdn_session = await self.get_session(
                        r.dc_id, is_media=True, is_cdn=True, temporary=True
                    )
                    _cdn_rate = TokenBucket(rate=dl_rate, burst=dl_burst)
                    _report_tasks = set()
                    _stop_requested = False
                    _cdn_hashes = {h.offset: h for h in r.file_hashes}

                    async def _hashes_covering(start: int, length: int) -> list:
                        covering = []
                        at = start

                        while at < start + length:
                            h = _cdn_hashes.pop(at, None)

                            if h is None:
                                for fetched in await session.invoke(
                                    raw.functions.upload.GetCdnFileHashes(
                                        file_token=r.file_token,
                                        offset=at
                                    )
                                ):
                                    _cdn_hashes[fetched.offset] = fetched

                                h = _cdn_hashes.pop(at, None)

                                CDNFileHashMismatch.check(
                                    h is not None,
                                    f"the CDN returned no hash covering offset {at}"
                                )

                            covering.append(h)
                            at = h.offset + h.limit

                        return covering

                    try:
                        while True:
                            await _cdn_rate.acquire()
                            r2 = await cdn_session.invoke(
                                raw.functions.upload.GetCdnFile(
                                    file_token=r.file_token,
                                    offset=offset_bytes,
                                    limit=chunk_size
                                ),
                                timeout=Session.MEDIA_WAIT_TIMEOUT
                            )

                            if isinstance(r2, raw.types.upload.CdnFileReuploadNeeded):
                                try:
                                    await session.invoke(
                                        raw.functions.upload.ReuploadCdnFile(
                                            file_token=r.file_token,
                                            request_token=r2.request_token
                                        )
                                    )
                                except VolumeLocNotFound:
                                    break
                                else:
                                    continue

                            chunk = r2.bytes

                            # https://core.telegram.org/cdn#decrypting-files
                            decrypted_chunk = await asyncio.get_running_loop().run_in_executor(
                                self.crypto_executor,
                                aes.ctr256_decrypt,
                                chunk,
                                r.encryption_key,
                                bytearray(r.encryption_iv[:-4] + (offset_bytes // 16).to_bytes(4, "big"))
                            )

                            hashes = await _hashes_covering(
                                offset_bytes, len(decrypted_chunk)
                            )

                            # https://core.telegram.org/cdn#verifying-files
                            def _check_all_hashes():
                                for h in hashes:
                                    at = h.offset - offset_bytes
                                    cdn_chunk = decrypted_chunk[at: at + h.limit]
                                    CDNFileHashMismatch.check(
                                        h.hash == sha256(cdn_chunk).digest(),
                                        "h.hash == sha256(cdn_chunk).digest()"
                                    )

                            await asyncio.get_running_loop().run_in_executor(self.crypto_executor, _check_all_hashes)

                            if _stop_requested:
                                raise pyrogram.StopTransmission

                            if _write_file is not None:
                                _write_file.write(decrypted_chunk)

                                if _written is not None:
                                    _written[0] += len(decrypted_chunk)

                            yield decrypted_chunk

                            current += 1
                            offset_bytes += chunk_size

                            if progress:
                                _now = time.monotonic()
                                if _now - _last_progress_time >= 0.1:
                                    _last_progress_time = _now

                                    _sent = min(offset_bytes, file_size) if file_size != 0 else offset_bytes
                                    _total = file_size

                                    async def report(_sent=_sent, _total=_total):
                                        nonlocal _stop_requested
                                        try:
                                            if inspect.iscoroutinefunction(progress):
                                                await progress(_sent, _total, *progress_args)
                                            else:
                                                await asyncio.get_running_loop().run_in_executor(
                                                    self.executor,
                                                    functools.partial(
                                                        progress, _sent, _total, *progress_args
                                                    ),
                                                )
                                        except pyrogram.StopTransmission:
                                            _stop_requested = True
                                        except Exception as e:
                                            log.warning(f"CDN download progress callback error: {e}")

                                    _t = asyncio.ensure_future(report())
                                    _report_tasks.add(_t)
                                    _t.add_done_callback(_report_tasks.discard)

                            if len(chunk) < chunk_size or current >= total:
                                break
                    finally:
                        for _t in list(_report_tasks):
                            if not _t.done():
                                _t.cancel()
                        await cdn_session.stop()
            except Exception:
                raise
            finally:
                await pool_lease.aclose()

    async def get_session(
        self,
        dc_id: Optional[int] = None,
        is_media: Optional[bool] = False,
        is_cdn: Optional[bool] = False,
        business_connection_id: Optional[str] = None,
        export_authorization: Optional[bool] = True,
        server_address: Optional[str] = None,
        port: Optional[int] = None,
        temporary: Optional[bool] = False,
        adopt_as_main: Optional[bool] = False
    ) -> "Session":
        """Get existing session or create a new one.

        Parameters:
            dc_id (``int``, *optional*):
                Datacenter identifier.

            is_media (``bool``, *optional*):
                Pass True to get or create a media session.

            is_cdn (``bool``, *optional*):
                Pass True to get or create a cdn session.

            business_connection_id (``str``, *optional*):
                Business connection identifier.

            export_authorization (``bool``, *optional*):
                Pass True to export authorization after creating the session.
                Used only when creating a new session.

            server_address (``str``, *optional*):
                Custom server address to connect to.
                Used only when creating a new session.

            port (``int``, *optional*):
                Custom port to connect to.
                Used only when creating a new session.

            temporary (``bool``, *optional*):
                Create temporary session instead of getting from storage.
                Used only when uploading/downloading and don't forget to stop it.

            adopt_as_main (``bool``, *optional*):
                Pass True to make the new session the client's main one before it
                connects, so a datacenter migration announces the new connection.
        """
        if not dc_id:
            dc_id = await self.storage.dc_id()

        if business_connection_id:
            dc_id = self.business_connections.get(business_connection_id)

            if dc_id is None:
                connection = await self.session.invoke(
                    raw.functions.account.GetBotBusinessConnection(
                        connection_id=business_connection_id
                    )
                )

                if not connection.updates:
                    raise ValueError(f"Empty updates in GetBotBusinessConnection response for {business_connection_id}")
                dc_id = self.business_connections[business_connection_id] = connection.updates[0].connection.dc_id

                while len(self.business_connections) > self.MAX_BUSINESS_CONNECTIONS:
                    self.business_connections.popitem(last=False)

        is_current_dc = await self.storage.dc_id() == dc_id

        if not temporary and is_current_dc and not is_media:
            return self.session

        sessions = self.media_sessions if is_media else self.sessions

        for cached in (self.media_sessions.get(dc_id), self.sessions.get(dc_id)):
            if cached is not None and cached.auth_key_rejected:
                for known in (self.media_sessions, self.sessions):
                    if known.get(dc_id) is not None and known[dc_id].auth_key == cached.auth_key:
                        utils.run_in_background(known.pop(dc_id).stop())

        if not temporary and sessions.get(dc_id):
            sessions[dc_id].last_used = time.monotonic()
            return sessions[dc_id]

        # Concurrent exports for one DC invalidate each other: AUTH_BYTES_INVALID.
        lock = self._session_locks.setdefault((dc_id, bool(is_media)), asyncio.Lock())

        async with lock:
            if not temporary and sessions.get(dc_id):
                sessions[dc_id].last_used = time.monotonic()
                return sessions[dc_id]

            if not server_address or not port:
                dc_option = await self.get_dc_option(dc_id, is_media=is_media, ipv6=self.ipv6, is_cdn=is_cdn)

                server_address = server_address or dc_option.ip_address
                port = port or dc_option.port

            if is_cdn:
                async with self._session_creation_gate:
                    auth_key = await Auth(
                        self,
                        dc_id,
                        await self.storage.test_mode(),
                        server_address=server_address,
                        port=port
                    ).create()
                export_authorization = False
            elif is_media:
                auth_key = (await self.get_session(dc_id)).auth_key
                export_authorization = False
            else:
                if not is_current_dc:
                    async with self._session_creation_gate:
                        auth_key = await Auth(
                            self,
                            dc_id,
                            await self.storage.test_mode(),
                            server_address=server_address,
                            port=port
                        ).create()
                else:
                    auth_key = await self.storage.auth_key()

            session = Session(
                self,
                dc_id,
                auth_key,
                await self.storage.test_mode(),
                is_media=is_media,
                is_cdn=is_cdn,
                server_address=server_address,
                port=port,
                crypto_executor=self.crypto_executor,
            )

            if adopt_as_main:
                self.session = session

            async with self._session_creation_gate:
                await session.start(max_attempts=Session.MAX_RETRIES)

            if not is_current_dc and export_authorization:
                for _ in range(3):
                    exported_auth = await self.invoke(
                        raw.functions.auth.ExportAuthorization(
                            dc_id=dc_id
                        )
                    )

                    try:
                        await session.invoke(
                            raw.functions.auth.ImportAuthorization(
                                id=exported_auth.id,
                                bytes=exported_auth.bytes
                            )
                        )
                    except AuthBytesInvalid:
                        await asyncio.sleep(1)
                        continue
                    else:
                        break
                else:
                    await session.stop()
                    raise AuthBytesInvalid

            if not temporary:
                sessions[dc_id] = session

            return session

    async def _make_media_session(
        self,
        dc_id: int,
        auth_key: bytes,
        server_address: Optional[str] = None,
        port: Optional[int] = None
    ) -> "Session":
        session = Session(
            self, dc_id, auth_key, await self.storage.test_mode(), is_media=True,
            server_address=server_address, port=port,
            crypto_executor=self.crypto_executor,
        )
        await session.start(max_attempts=Session.MAX_RETRIES)
        return session

    @contextlib.asynccontextmanager
    async def _media_pool(self, dc_id: int, n: int):
        self._media_pool_demand[dc_id] = self._media_pool_demand.get(dc_id, 0) + n
        self._media_pool_users[dc_id] = self._media_pool_users.get(dc_id, 0) + 1
        task = asyncio.ensure_future(
            self._get_media_session_pool(
                dc_id, min(self._media_pool_demand[dc_id], self.MEDIA_POOL_CAP)
            )
        )
        task.add_done_callback(lambda t: t.cancelled() or t.exception())

        try:
            yield task
        finally:
            self._media_pool_users[dc_id] -= 1
            remaining = self._media_pool_demand.get(dc_id, n) - n

            if remaining > 0:
                self._media_pool_demand[dc_id] = remaining
            else:
                self._media_pool_demand.pop(dc_id, None)

    async def _get_media_session_pool(self, dc_id: int, n: int) -> list:
        lock = self._media_sessions_locks.setdefault(dc_id, asyncio.Lock())
        async with lock:
            pool = []

            for session in self.media_session_pools.get(dc_id, []):
                if not session.auth_key_rejected and (session.is_started.is_set() or session.is_restarting):
                    session.last_used = time.monotonic()
                    pool.append(session)
                else:
                    # dropping it here puts it out of the reaper's reach, and its
                    # socket, ping task and receive task outlive the client
                    utils.run_in_background(session.stop())

            needed = n - len(pool)
            if needed > 0:
                media = await self.get_session(dc_id, is_media=True)

                while needed > 0:
                    chunk = min(needed, 3)
                    async with self._session_creation_gate:
                        results = await asyncio.gather(*(
                            self._make_media_session(
                                dc_id, media.auth_key, media.server_address, media.port
                            )
                            for _ in range(chunk)
                        ), return_exceptions=True)

                    failed = [r for r in results if isinstance(r, BaseException)]
                    pool.extend(r for r in results if not isinstance(r, BaseException))

                    if failed:
                        if not pool:
                            raise failed[0]

                        log.warning(
                            "Media pool for DC %s is short by %d session(s): %s",
                            dc_id, needed - (chunk - len(failed)),
                            str(failed[0]) or type(failed[0]).__name__,
                        )
                        break

                    needed -= chunk
            self.media_session_pools[dc_id] = pool
            return list(pool)

    async def get_dc_option(
        self,
        dc_id: Optional[int] = None,
        is_media: bool = False,
        is_cdn: bool = False,
        ipv6: bool = False
    ) -> "raw.types.DcOption":
        self.__config = await self.invoke(raw.functions.help.GetConfig())

        if dc_id is None:
            dc_id = self.__config.this_dc

        options = [dc for dc in self.__config.dc_options if dc.id == dc_id and dc.ipv6 == ipv6] # type: List[raw.types.DcOption]

        if not options:
            raise ValueError(f"DC{dc_id} not found")

        if is_cdn:
            cdn_options = [dc for dc in options if dc.cdn]

            if cdn_options:
                return cdn_options[0]

            log.debug(
                "No CDN datacenter found for DC%s, falling back to media DC",
                dc_id
            )

            is_media = True

        if is_media:
            media_options = [dc for dc in options if dc.media_only]

            if media_options:
                return media_options[0]

            log.debug(
                "No media datacenter found for DC%s, falling back to prod DC",
                dc_id
            )

        prod_options = [dc for dc in options if not dc.media_only]

        if prod_options:
            return prod_options[0]

        raise ValueError("No suitable DC found")

    async def set_dc(
        self,
        dc_id: Optional[int] = None,
        server_address: Optional[str] = None,
        port: Optional[int] = None
    ):
        """Set configuration for the specified datacenter.

        .. note::

            Be careful with this method, you can easily break your session.

        Parameters:
            dc_id (``int``, *optional*):
                Datacenter identifier.
                Defaults to the current datacenter.

            server_address (``str``, *optional*):
                Custom server address.

            port (``int``, *optional*):
                Custom port.
        """
        if not self.__config:
            self.__config = await self.invoke(raw.functions.help.GetConfig())

        dc_id = dc_id or self.__config.this_dc
        dc_option = await self.get_dc_option(dc_id, ipv6=self.ipv6)

        server_address = server_address or dc_option.ip_address
        port = port or dc_option.port

        await self.storage.dc_id(dc_id)
        await self.storage.server_address(server_address)
        await self.storage.port(port)

        if self.session.server_address != server_address or self.session.port != port:
            self.session.server_address = server_address
            self.session.port = port

            await self.session.restart()
            log.info("Changed session DC%s address to %s:%s", dc_id, server_address, port)
        else:
            log.info("Session DC%s address is already %s:%s", dc_id, server_address, port)

    @property
    def server_time(self) -> float:
        return MsgId.now()

    def guess_mime_type(self, filename: Union[str, BytesIO]) -> Optional[str]:
        if hasattr(filename, "read"):
            filename = getattr(filename, "name", "")

        if not isinstance(filename, (str, os.PathLike)):
            return None

        result = self.mimetypes.guess_type(filename)

        return result[0] if result else None

    def guess_extension(self, mime_type: str) -> Optional[str]:
        return self.mimetypes.guess_extension(mime_type)


class Cache:
    def __init__(self, capacity: int):
        self.capacity = capacity
        self.store: "OrderedDict" = OrderedDict()

    def __getitem__(self, key):
        value = self.store.pop(key, None)
        if value is not None:
            self.store[key] = value
        return value

    def get(self, key, default=None):
        value = self.__getitem__(key)
        return value if value is not None else default

    def pop(self, key, default=None):
        return self.store.pop(key, default)

    def __setitem__(self, key, value):
        if key in self.store:
            del self.store[key]

        self.store[key] = value

        if len(self.store) > self.capacity:
            self.store.popitem(last=False)

