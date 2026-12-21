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
import bisect
import logging
import os
import struct
import time
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha1
from io import BytesIO
from typing import Optional

import warpcrypto

import pyrogram
from pyrogram import utils
from pyrogram import raw
from pyrogram.connection import Connection, transport_error
from pyrogram.connection.proxy import client_proxy_address
from pyrogram.crypto.executor import get_crypto_executor
from pyrogram.errors import (
    RPCError, InternalServerError, AuthKeyDuplicated, FloodWait, FloodPremiumWait, ServiceUnavailable,
    BadMsgNotification, SecurityCheckMismatch
)
from pyrogram.raw.all import layer
from pyrogram.raw.core import TLObject, Message, MsgContainer, Int, FutureSalts
from .internals import MsgId, MsgFactory

log = logging.getLogger(__name__)


def _serialize_file_part(data: TLObject) -> Optional[bytes]:
    if isinstance(data, raw.functions.upload.SaveBigFilePart):
        header = struct.pack(
            "<Iqii", data.ID, data.file_id, data.file_part, data.file_total_parts
        )
    elif isinstance(data, raw.functions.upload.SaveFilePart):
        header = struct.pack("<Iqi", data.ID, data.file_id, data.file_part)
    else:
        return None

    length = len(data.bytes)

    if length > 253:
        prefix = b"\xfe" + length.to_bytes(3, "little")
        padding = -length % 4
    else:
        prefix = bytes((length,))
        padding = -(length + 1) % 4

    return b"".join((header, prefix, data.bytes, bytes(padding)))


class Result:
    def __init__(self):
        self.value = None
        self.event = asyncio.Event()


class ConnectionLost:
    pass


class Session:
    START_TIMEOUT = 2
    WAIT_TIMEOUT = 15
    MEDIA_WAIT_TIMEOUT = int(os.environ.get("WZGRAM_MEDIA_TIMEOUT", 60))
    SLEEP_THRESHOLD = 10
    MAX_RETRIES = 10
    KEY_REJECTIONS = 3
    ACKS_THRESHOLD = 10
    PING_INTERVAL = 5
    STORED_MSG_IDS_MAX_SIZE = 1000 * 2
    MAX_SKEW_AHEAD = 30
    MAX_SKEW_BEHIND = 300
    MAX_SKEW_BREACHES = 3
    MAX_INFLIGHT_PACKETS = int(os.environ.get("WZGRAM_MAX_INFLIGHT_PACKETS", 16))
    MAX_INFLIGHT_MEDIA = int(os.environ.get("WZGRAM_MAX_INFLIGHT_MEDIA", 6))
    MAX_PENDING_UPDATES = int(os.environ.get("WZGRAM_MAX_PENDING_UPDATES", 256))
    INLINE_CRYPTO_MAX = int(os.environ.get("WZGRAM_INLINE_CRYPTO_MAX", 32 * 1024))

    # A new pool of salts is asked for when the pool is empty or the salt in use has
    #  under a minute left, and never more often than once a minute. Thresholds and
    #  count are TDLib's:
    #  https://github.com/tdlib/td/blob/d1085f9cebc5a62379991ae1652673954f229c1f/td/mtproto/AuthData.h#L233-L245
    FUTURE_SALTS_COUNT = 64
    FUTURE_SALTS_THRESHOLD = 60
    FUTURE_SALTS_INTERVAL = 60

    TRANSPORT_ERRORS = Connection.TRANSPORT_ERRORS

    def __init__(
        self,
        client: "pyrogram.Client",
        dc_id: int,
        auth_key: bytes,
        test_mode: bool,
        is_media: bool = False,
        is_cdn: bool = False,
        server_address: Optional[str] = None,
        port: Optional[int] = None,
        crypto_executor: Optional[ThreadPoolExecutor] = None
    ):
        self.client = client
        self.dc_id = dc_id
        self.auth_key = auth_key
        self.test_mode = test_mode
        self.is_media = is_media
        self.is_cdn = is_cdn
        self.server_address = server_address
        self.port = port
        self.crypto_executor = crypto_executor or get_crypto_executor()

        self.connection = None

        self.auth_key_id = sha1(auth_key).digest()[-8:]

        self.session_id = os.urandom(8)
        self.msg_factory = MsgFactory()

        self.salt = 0

        # A salt is retired every so often and a session holding a single one is
        #  rejected once it is: https://core.telegram.org/mtproto/description
        #  The pool keeps the salts that follow it as (valid_since, valid_until, salt)
        #  on the monotonic clock, so neither the local clock nor a resynced MTProto
        #  time offset can move the switch-over.
        self._salt_valid_until = 0.0
        self._future_salts: list[tuple[float, float, int]] = []
        self._future_salts_requested_at: Optional[float] = None

        self.pending_acks = set()

        self.results = {}

        self.stored_msg_ids = []

        self._handler_lock = asyncio.Lock()
        self._packet_tasks = set()
        self._packet_semaphore = asyncio.Semaphore(Session.MAX_INFLIGHT_PACKETS)
        self._update_semaphore = asyncio.Semaphore(32)
        self._pending_updates = 0
        self._dropped_updates = 0
        self._invoke_semaphore = (
            asyncio.Semaphore(Session.MAX_INFLIGHT_MEDIA) if is_media else None
        )

        self.ping_task = None
        self.ping_task_event = asyncio.Event()

        self.recv_task = None

        self._restart_lock = asyncio.Lock()
        self._restart_done = asyncio.Event()
        self._restart_done.set()

        self._skew_breaches = 0
        self._msg_id_floor = 0
        self._teardown_started = False
        self._key_rejections = 0

        self.is_started = asyncio.Event()
        self._start_exc = None
        self._start_active = False
        self._start_completed = asyncio.Event()
        self._stopping = False
        self._closed = False

        try:
            self.loop = asyncio.get_running_loop()
        except RuntimeError:
            self.loop = asyncio.get_event_loop_policy().get_event_loop()

        self.last_packet_received = 0.0
        self.last_used = time.monotonic()

    def _adopt_running_loop(self):
        """Move the session onto the running loop, ready to be started there.

        A client started on one ``asyncio.run`` and called on the next finds this
        session's tasks and socket on a loop that is gone, and its locks, events
        and semaphores bound to it. Everything loop-bound is made anew and the
        session is marked not started, so the next request restarts it here
        instead of timing out against a connection nobody reads.
        """
        self.loop = asyncio.get_running_loop()

        self._handler_lock = asyncio.Lock()
        self._packet_semaphore = asyncio.Semaphore(Session.MAX_INFLIGHT_PACKETS)
        self._update_semaphore = asyncio.Semaphore(32)
        self._pending_updates = 0

        if self._invoke_semaphore is not None:
            self._invoke_semaphore = asyncio.Semaphore(Session.MAX_INFLIGHT_MEDIA)

        self.ping_task_event = asyncio.Event()

        self._restart_lock = asyncio.Lock()
        self._restart_done = asyncio.Event()
        self._restart_done.set()

        self.is_started = asyncio.Event()
        self._start_active = False
        self._start_completed = asyncio.Event()

    async def start(self, max_attempts: Optional[int] = None):
        if self.loop is not asyncio.get_running_loop():
            self._adopt_running_loop()

        self._stopping = False
        self._start_exc = None
        self._start_active = True
        self._start_completed.clear()
        attempt = 0
        try:
            while True:
                attempt += 1

                if self._closed:
                    return

                self._stopping = False
                self._teardown_started = False
                self._skew_breaches = 0
                self._msg_id_floor = 0
                self.connection = self.client.connection_factory(
                    self.dc_id,
                    self.test_mode,
                    self.client.ipv6,
                    self.client.proxy,
                    self.is_media,
                    protocol_factory=self.client.protocol_factory,
                    crypto_executor=self.crypto_executor,
                    loop=self.loop,
                    server_address=self.server_address,
                    port=self.port,
                )

                handshake_timeout = min(self.START_TIMEOUT * attempt, self.WAIT_TIMEOUT)

                try:
                    await self.connection.connect()

                    self.recv_task = asyncio.create_task(self.recv_worker())

                    await self.send(raw.functions.Ping(ping_id=0), timeout=handshake_timeout)

                    # Telegram wants to know which proxy a client sits behind.
                    proxy_address = client_proxy_address(self.client.proxy)
                    client_proxy = None

                    if proxy_address is not None:
                        client_proxy = raw.types.InputClientProxy(
                            address=proxy_address.hostname,
                            port=proxy_address.port
                        )

                    if not self.is_cdn:
                        await self.send(
                            raw.functions.InvokeWithLayer(
                                layer=layer,
                                query=raw.functions.InitConnection(
                                    api_id=await self.client.storage.api_id(),
                                    app_version=self.client.app_version,
                                    device_model=self.client.device_model,
                                    system_version=self.client.system_version,
                                    system_lang_code=self.client.lang_code,
                                    lang_code=self.client.lang_code,
                                    lang_pack="",
                                    query=raw.functions.help.GetConfig(),
                                    params=(
                                        utils.obj_to_jsonvalue(self.client.init_connection_params)
                                        if self.client.init_connection_params
                                        else None
                                    ),
                                    proxy=client_proxy,
                                )
                            ),
                            timeout=handshake_timeout
                        )

                    self.ping_task = asyncio.create_task(self.ping_worker())

                    log.info("Session initialized: Layer %s", layer)
                    log.info("Device: %s - %s", self.client.device_model, self.client.app_version)
                    log.info("System: %s (%s)", self.client.system_version, self.client.lang_code)
                except AuthKeyDuplicated as e:
                    self._start_exc = e
                    await self._stop()
                    raise e
                except (FloodWait, FloodPremiumWait) as e:
                    await self._stop()

                    if self._closed:
                        return

                    if max_attempts is not None and attempt >= max_attempts:
                        self._start_exc = e
                        raise

                    backoff = min(e.value, 30)
                    # an unbounded start logs its way through an outage; at debug
                    # only, a client that cannot reach Telegram looks hung
                    (log.warning if attempt >= 3 else log.debug)(
                        "Session start attempt %d flood-limited, retrying in %ss",
                        attempt, backoff
                    )
                    await asyncio.sleep(backoff)
                except (InternalServerError, ServiceUnavailable, TimeoutError, OSError) as e:
                    await self._stop()

                    if self._closed:
                        return

                    if max_attempts is not None and attempt >= max_attempts:
                        self._start_exc = e
                        raise

                    backoff = min(2 ** (attempt - 1), 30)
                    (log.warning if attempt >= 3 else log.debug)(
                        "Session start attempt %d failed, retrying in %ss: %s",
                        attempt, backoff, str(e) or type(e).__name__
                    )
                    await asyncio.sleep(backoff)
                except RPCError as e:
                    self._start_exc = e
                    await self._stop()
                    raise
                except (Exception, asyncio.CancelledError) as e:
                    self._start_exc = e
                    await self._stop()
                    raise e
                else:
                    break

            if self._closed:
                await self._stop()
                return

            self.is_started.set()

            log.info("Session started")
        finally:
            self._start_active = False
            self._start_completed.set()

        if self is self.client.session and callable(self.client.connect_handler):
            try:
                await self.client.connect_handler(self.client, self)
            except (Exception, asyncio.CancelledError) as e:
                log.exception(e)

    async def stop(self):
        self._closed = True

        await self._stop()

    async def _stop(self):
        self.is_started.clear()
        self._stopping = True

        self.ping_task_event.set()

        # tasks a session started on a loop that has since gone (a client stopped on
        # a later asyncio.run) cannot be awaited from this one; they are dropped
        if self.ping_task is not None and not utils.left_on_another_loop(self.ping_task):
            try:
                await self.ping_task
            except (Exception, asyncio.CancelledError):
                pass

        self.ping_task_event.clear()

        if (
            self.recv_task
            and self.recv_task is not asyncio.current_task()
            and not utils.left_on_another_loop(self.recv_task)
        ):
            self.recv_task.cancel()
            try:
                await self.recv_task
            except (Exception, asyncio.CancelledError):
                pass

        packet_tasks = [task for task in self._packet_tasks if not utils.left_on_another_loop(task)]

        for task in packet_tasks:
            task.cancel()
        if self._packet_tasks:
            await asyncio.gather(*packet_tasks, return_exceptions=True)
            self._packet_tasks.clear()

        self.stored_msg_ids.clear()
        self._msg_id_floor = 0

        if self.connection:
            await self.connection.close()

        self._fail_pending()

        if self is self.client.session and callable(self.client.disconnect_handler):
            try:
                await self.client.disconnect_handler(self.client)
            except (Exception, asyncio.CancelledError) as e:
                log.exception(e)

        log.info("Session stopped")

    def _fail_pending(self, value=ConnectionLost):
        for result in self.results.values():
            if result.value is None:
                result.value = value
            result.event.set()

    @property
    def auth_key_rejected(self) -> bool:
        return self._key_rejections >= self.KEY_REJECTIONS

    @property
    def is_restarting(self) -> bool:
        return self._restart_lock.locked() or self._start_active

    async def restart(self):
        if self._closed:
            return

        if self._restart_lock.locked():
            await self._restart_done.wait()
            return
        async with self._restart_lock:
            self._restart_done.clear()
            try:
                await self._stop()

                if self._closed:
                    return

                if getattr(self.client.storage, "conn", True) is None:
                    await self.client.storage.open()
                await self.start(max_attempts=self.MAX_RETRIES)
            finally:
                self._restart_done.set()

    async def _teardown(self, reason: str):
        if self._teardown_started:
            return

        self._teardown_started = True

        log.warning("Discarding packet and closing connection: %s", reason)

        utils.run_in_background(self._safe_restart())

    async def handle_packet(self, packet):
        try:
            # a thread hand-off costs a flat ~110us; a packet this size costs
            # single-digit microseconds to decrypt, so below the threshold the
            # executor is pure overhead. Above it a transfer part would stall the
            # loop for milliseconds, which is what the pool is for.
            if len(packet) <= Session.INLINE_CRYPTO_MAX:
                msg_id, seq_no, length, body_bytes, total_len = warpcrypto.unpack_message(
                    packet,
                    self.session_id,
                    self.auth_key,
                    self.auth_key_id
                )
            else:
                msg_id, seq_no, length, body_bytes, total_len = await asyncio.get_running_loop().run_in_executor(
                    self.connection.protocol.crypto_executor,
                    warpcrypto.unpack_message,
                    packet,
                    self.session_id,
                    self.auth_key,
                    self.auth_key_id
                )
        except Exception as e:
            log.warning("Failed to decrypt packet: %s %s", type(e).__name__, e)
            return

        self.last_packet_received = time.monotonic()

        if self._teardown_started:
            return

        try:
            # https://core.telegram.org/mtproto/security_guidelines#checking-message-length
            padding_len = total_len - 16 - length
            SecurityCheckMismatch.check(12 <= padding_len <= 1024, "12 <= len(padding) <= 1024")
            SecurityCheckMismatch.check(total_len % 4 == 0, "len(data) % 4 == 0")

            # https://core.telegram.org/mtproto/security_guidelines#checking-msg-id
            SecurityCheckMismatch.check(msg_id % 2 != 0, "message.msg_id % 2 != 0")
        except SecurityCheckMismatch as e:
            await self._teardown(str(e))
            return

        body = TLObject.read(BytesIO(body_bytes))
        message = Message(body, msg_id, seq_no, length)

        messages = (
            message.body.messages
            if isinstance(message.body, MsgContainer)
            else [message]
        )

        log.debug("Received: %s", message)

        for msg in messages:
            if msg.seq_no % 2 != 0:
                async with self._handler_lock:
                    if msg.msg_id not in self.pending_acks:
                        self.pending_acks.add(msg.msg_id)

            is_bad_notification = isinstance(
                msg.body, (raw.types.BadMsgNotification, raw.types.BadServerSalt)
            )

            if isinstance(msg.body, raw.types.BadServerSalt):
                self._set_salt(msg.body.new_server_salt)

            rejected = is_bad_notification and msg.body.error_code in (16, 17)

            async with self._handler_lock:
                if rejected or not self.stored_msg_ids:
                    MsgId.sync(msg.msg_id, rejected)

                if len(self.stored_msg_ids) > Session.STORED_MSG_IDS_MAX_SIZE:
                    cut = Session.STORED_MSG_IDS_MAX_SIZE // 2
                    self._msg_id_floor = self.stored_msg_ids[cut - 1]
                    del self.stored_msg_ids[:cut]

                replayed = None
                skew = None

                if self.stored_msg_ids:
                    if msg.msg_id <= self._msg_id_floor:
                        replayed = "The msg_id is below the replay window"
                    else:
                        index = bisect.bisect_left(self.stored_msg_ids, msg.msg_id)

                        if index < len(self.stored_msg_ids) and self.stored_msg_ids[index] == msg.msg_id:
                            replayed = "The msg_id is equal to any of the stored values"

                    if replayed is None and not is_bad_notification:
                        time_diff = (msg.msg_id >> 32) - MsgId.now()

                        if time_diff > Session.MAX_SKEW_AHEAD or time_diff < -Session.MAX_SKEW_BEHIND:
                            skew = time_diff

                if replayed is not None:
                    log.debug("Discarding message: %s", replayed)
                    continue

                if skew is not None:
                    self._skew_breaches += 1

                    log.debug(
                        "Discarding message %ss out of step (%s/%s)",
                        int(skew), self._skew_breaches, Session.MAX_SKEW_BREACHES
                    )

                    if self._skew_breaches >= Session.MAX_SKEW_BREACHES:
                        self._skew_breaches = 0
                        MsgId.sync(msg.msg_id)

                        log.warning(
                            "Client clock is %ss out of step with the server; "
                            "time offset resynchronised to %.1fs",
                            int(skew), MsgId.time_offset
                        )

                    continue

                self._skew_breaches = 0
                bisect.insort(self.stored_msg_ids, msg.msg_id)

            if isinstance(msg.body, (raw.types.MsgDetailedInfo, raw.types.MsgNewDetailedInfo)):
                self.pending_acks.add(msg.body.answer_msg_id)
                continue

            if isinstance(msg.body, raw.types.NewSessionCreated):
                self._set_salt(msg.body.server_salt)
                continue

            msg_id = None

            if is_bad_notification:
                msg_id = msg.body.bad_msg_id
            elif isinstance(msg.body, (FutureSalts, raw.types.RpcResult)):
                msg_id = msg.body.req_msg_id
            elif isinstance(msg.body, raw.types.Pong):
                msg_id = msg.body.msg_id
            else:
                if self.client is not None:
                    self._schedule_update(msg.body)

            if msg_id in self.results:
                self.results[msg_id].value = getattr(msg.body, "result", msg.body)
                self.results[msg_id].event.set()

        async with self._handler_lock:
            ack_ids = None
            if len(self.pending_acks) >= self.ACKS_THRESHOLD:
                ack_ids = list(self.pending_acks)
                self.pending_acks.clear()

        if ack_ids:
            log.debug("Sending %s acks", len(ack_ids))

            try:
                await self.send(raw.types.MsgsAck(msg_ids=ack_ids), False)
            except OSError:
                # Still owed: keep them for the next flush
                async with self._handler_lock:
                    self.pending_acks.update(ack_ids)

    async def ping_worker(self):
        log.info("PingTask started")

        while True:
            try:
                await asyncio.wait_for(self.ping_task_event.wait(), self.PING_INTERVAL)
            except asyncio.TimeoutError:
                pass
            else:
                break

            try:
                await self.send(
                    raw.functions.PingDelayDisconnect(
                        ping_id=0, disconnect_delay=self.WAIT_TIMEOUT + 10
                    ), False
                )

                await self.flush_acks()
            except (OSError, TimeoutError, RPCError):
                pass

            if self.ping_task_event.is_set():
                break

            try:
                await self._update_future_salts()
            # Only logged: the salt in use still has a minute left, and a
            #  BadServerSalt recovers the session anyway.
            except (OSError, RPCError, BadMsgNotification) as e:
                log.info("Could not get future salts: %s: %s", type(e).__name__, e)

        log.info("PingTask stopped")

    def _set_salt(self, salt: int):
        """Take a salt the server handed out directly.

        The server only does so when the salt the session holds is not the one it
        expects, so the pool that salt came from is dropped and asked for again.
        """
        self.salt = salt
        self._salt_valid_until = 0.0
        self._future_salts.clear()

    def _current_salt(self) -> int:
        """Get the salt to pack with, moving on to the pooled ones that are due"""
        if self._future_salts:
            now = time.monotonic()

            while self._future_salts and self._future_salts[0][0] <= now:
                _, self._salt_valid_until, self.salt = self._future_salts.pop(0)

        return self.salt

    def _future_salts_due(self) -> bool:
        now = time.monotonic()

        if (
            self._future_salts_requested_at is not None
            and now - self._future_salts_requested_at < self.FUTURE_SALTS_INTERVAL
        ):
            return False

        # Promote first, so the deadline checked is the one of the salt in use.
        self._current_salt()

        return (
            not self._future_salts
            or self._salt_valid_until - now <= self.FUTURE_SALTS_THRESHOLD
        )

    async def _update_future_salts(self):
        if not self._future_salts_due():
            return

        self._future_salts_requested_at = time.monotonic()

        # START_TIMEOUT rather than WAIT_TIMEOUT: stop() waits on the ping task, and
        #  an answer that never comes is simply asked for again a minute later.
        answer = await self.send(
            raw.functions.GetFutureSalts(num=self.FUTURE_SALTS_COUNT),
            timeout=self.START_TIMEOUT
        )

        # Anything else must not end the ping task: the pool is asked for again later.
        if not isinstance(answer, FutureSalts):
            log.info("Could not get future salts: unexpected answer %s", type(answer).__name__)
            return

        # The answer's `now` is the server's clock: each salt is placed relative to
        #  it, so a local clock or time offset that is off does not shift them.
        received_at = time.monotonic()

        self._future_salts = sorted(
            (
                received_at + salt.valid_since - answer.now,
                received_at + salt.valid_until - answer.now,
                salt.salt
            )
            for salt in answer.salts
        )

        self._current_salt()

    async def flush_acks(self):
        """Send whatever acks are owed, however few.

        handle_packet only flushes once ACKS_THRESHOLD of them pile up, so a link
        that goes quiet below that mark leaves them owed - and the server keeps
        re-delivering the updates they belong to for as long as the client runs.
        """
        async with self._handler_lock:
            if not self.pending_acks:
                return

            ack_ids = list(self.pending_acks)
            self.pending_acks.clear()

        log.debug("Sending %s acks", len(ack_ids))

        try:
            await self.send(raw.types.MsgsAck(msg_ids=ack_ids), False)
        except BaseException:
            # Still owed: keep them for the next flush
            async with self._handler_lock:
                self.pending_acks.update(ack_ids)
            raise

    def _schedule_update(self, body):
        if self._pending_updates >= Session.MAX_PENDING_UPDATES:
            self._dropped_updates += 1

            if self._dropped_updates == 1:
                log.warning(
                    "Dropping %s: %s update batches are already waiting for handlers, "
                    "handlers cannot keep up with the update rate. Consider raising "
                    "`workers` or moving slow work off the handler.",
                    type(body).__name__, self._pending_updates
                )

            return

        task = utils.run_in_background(self._run_update(body))
        self._pending_updates += 1
        task.add_done_callback(self._update_done)

    def _update_done(self, _task):
        self._pending_updates -= 1

        if self._dropped_updates and self._pending_updates <= Session.MAX_PENDING_UPDATES // 2:
            log.warning("Dropped %s update batches while handlers were busy", self._dropped_updates)
            self._dropped_updates = 0

    async def _run_update(self, body):
        async with self._update_semaphore:
            await self.client.handle_updates(body)

    async def _handle_packet_wrapper(self, packet):
        task = asyncio.current_task()
        self._packet_tasks.add(task)
        try:
            await self.handle_packet(packet)
        except asyncio.CancelledError:
            pass
        except Exception:
            log.exception("Error handling packet")
        finally:
            self._packet_tasks.discard(task)

    async def recv_worker(self):
        log.info("NetworkTask started")

        while True:
            try:
                packet = await self.connection.recv()
            except TimeoutError:
                log.debug("Socket read timed out, continuing")
                continue
            except Exception as e:
                if self._teardown_started or self._stopping:
                    log.debug("Receive loop ending after a deliberate teardown")
                else:
                    log.exception("Error receiving packet")

                self._fail_pending(ConnectionResetError(str(e) or type(e).__name__))

                if self.is_started.is_set():
                    await self._safe_restart()
                break

            reason = transport_error(packet)

            if reason is None:
                self._key_rejections = 0
            elif packet and int.from_bytes(packet, "little", signed=True) == -404:
                self._key_rejections += 1

            if reason is not None:
                log.warning(reason)

                self._fail_pending(ConnectionResetError(reason))

                if self.is_started.is_set():
                    await self._safe_restart()

                break

            if self._stopping:
                continue

            await self._packet_semaphore.acquire()

            if self._stopping:
                self._packet_semaphore.release()
                break

            task = asyncio.create_task(self._handle_packet_wrapper(packet))
            # the semaphore it took, not whatever the session holds when it ends
            task.add_done_callback(lambda _, slots=self._packet_semaphore: slots.release())

        log.info("NetworkTask stopped")

    async def _safe_restart(self):
        try:
            await self.restart()
        except (Exception, asyncio.CancelledError) as e:
            log.error("Session restart failed: %s", e)

    async def send(self, data: TLObject, wait_response: bool = True, timeout: float = WAIT_TIMEOUT,
                   retry: int = 0):
        if self.connection is None or self.connection.protocol is None:
            raise OSError("Connection is not established")

        serialized = _serialize_file_part(data)
        if serialized is None:
            serialized = data.write()

        message = self.msg_factory(data, len(serialized))
        msg_id = message.msg_id

        if wait_response:
            self.results[msg_id] = Result()

        log.debug("Sent: %s", message)

        delivered = False
        salt = self._current_salt()

        try:
            if len(serialized) <= Session.INLINE_CRYPTO_MAX:
                payload = warpcrypto.pack_message(
                    message.msg_id,
                    message.seq_no,
                    serialized,
                    salt,
                    self.session_id,
                    self.auth_key,
                    self.auth_key_id
                )
            else:
                payload = await asyncio.get_running_loop().run_in_executor(
                    self.connection.protocol.crypto_executor,
                    warpcrypto.pack_message,
                    message.msg_id,
                    message.seq_no,
                    serialized,
                    salt,
                    self.session_id,
                    self.auth_key,
                    self.auth_key_id
                )

            try:
                await asyncio.wait_for(self.connection.send(payload), timeout=timeout or self.WAIT_TIMEOUT)
            except asyncio.TimeoutError:
                raise TimeoutError("Request send timed out")

            delivered = True
        finally:
            if wait_response and not delivered:
                self.results.pop(msg_id, None)

        if wait_response:
            try:
                try:
                    await asyncio.wait_for(self.results[msg_id].event.wait(), timeout)
                except asyncio.TimeoutError:
                    pass
            finally:
                result = self.results.pop(msg_id, None)
                result = result.value if result is not None else None

            if result is ConnectionLost:
                raise ConnectionResetError("Connection lost while awaiting a response")

            if isinstance(result, BaseException):
                raise ConnectionResetError(str(result))

            if result is None:
                raise TimeoutError("Request timed out")

            if isinstance(result, raw.types.RpcError):
                if isinstance(data, (raw.functions.InvokeWithoutUpdates, raw.functions.InvokeWithTakeout)):
                    data = data.query

                RPCError.raise_it(result, type(data))

            if isinstance(result, raw.types.BadMsgNotification):
                if retry > 1:
                    raise BadMsgNotification(result.error_code)
                return await self.send(data, wait_response, timeout, retry + 1)

            if isinstance(result, raw.types.BadServerSalt):
                if retry > 3:
                    raise BadMsgNotification(result.error_code)
                # handle_packet has already taken the new salt, so this only re-sends.
                return await self.send(data, wait_response, timeout, retry + 1)

            return result

    async def _wait_started(self):
        if self._start_active:
            await self._start_completed.wait()

        if self._closed:
            raise ConnectionError("Session is stopped")

        if not self.is_started.is_set():
            await self.restart()

        if not self.is_started.is_set() and self._start_exc is not None:
            raise self._start_exc

    async def invoke(
        self,
        query: TLObject,
        retries: int = MAX_RETRIES,
        timeout: float = WAIT_TIMEOUT,
        sleep_threshold: float = SLEEP_THRESHOLD
    ):
        self.last_used = time.monotonic()

        if self.loop is not asyncio.get_running_loop() and not self._closed:
            self._adopt_running_loop()

        if self._invoke_semaphore is None:
            return await self._invoke(query, retries, timeout, sleep_threshold)

        async with self._invoke_semaphore:
            return await self._invoke(query, retries, timeout, sleep_threshold)

    async def _invoke(
        self,
        query: TLObject,
        retries: int,
        timeout: float,
        sleep_threshold: float
    ):
        slept = 0.0
        flood_budget = sleep_threshold * Session.MAX_RETRIES
        retries = max(1, retries)
        attempt = 0

        while retries > 0:
            if not self.is_started.is_set():
                await self._wait_started()

            if isinstance(query, (raw.functions.InvokeWithoutUpdates,
                                  raw.functions.InvokeWithTakeout,
                                  raw.functions.InvokeWithReCaptcha)):
                inner_query = query.query
            else:
                inner_query = query

            query_name = ".".join(inner_query.QUALNAME.split(".")[1:])

            try:
                return await self.send(query, timeout=timeout)
            except (FloodWait, FloodPremiumWait) as e:
                amount = e.value

                if amount > sleep_threshold >= 0:
                    raise

                if sleep_threshold >= 0 and slept + amount > flood_budget:
                    raise

                slept += amount

                log.warning('[%s] Waiting for %s seconds before continuing (required by "%s")',
                            self.client.name, amount, query_name)

                await asyncio.sleep(amount)
            except (OSError, InternalServerError, ServiceUnavailable, TimeoutError) as e:
                retries -= 1
                if retries == 0:
                    raise

                attempt += 1

                (log.warning if retries < 2 else log.info)(
                    '[%s] Retrying "%s" (attempt %s/%s) due to: %s',
                    self.client.name, query_name,
                    Session.MAX_RETRIES - retries, Session.MAX_RETRIES,
                    str(e) or repr(e)
                )

                if isinstance(e, ConnectionResetError):
                    await asyncio.sleep(0.1)
                elif isinstance(e, (InternalServerError, ServiceUnavailable)) or (
                    isinstance(e, TimeoutError)
                    and time.monotonic() - self.last_packet_received < self.WAIT_TIMEOUT
                ):
                    await asyncio.sleep(min(2 ** (attempt - 1), 30))
                else:
                    await self.restart()

        raise TimeoutError("Exceeded maximum number of retries")
