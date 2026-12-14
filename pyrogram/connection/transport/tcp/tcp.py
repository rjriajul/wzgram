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
import hashlib
import ipaddress
import logging
import os
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from typing import ClassVar, Final, NamedTuple, Optional, Tuple

from python_socks import ProxyError, ProxyType
from python_socks.async_.asyncio import Proxy as SocksProxy

from pyrogram.connection.proxy import (
    MARKED_SECRET_SIZE,
    OBFUSCATED2_SECRET_SIZE,
    HTTPProxy,
    MTProxy,
    Proxy,
    SOCKS4Proxy,
    SOCKS5Proxy,
    WebProxy,
    uses_random_padding,
)
from pyrogram.crypto import aes, faketls
from pyrogram.crypto.executor import get_crypto_executor
from pyrogram.enums import ProxyScheme

from .faketls_records import GREETING_RESPONSE_PREFIXES, RECORD_LENGTH_SIZE, FakeTlsRecords
from .web_proxy_carrier import WebCarrierError, WebProxyCarrier

log = logging.getLogger(__name__)


# The first four bytes an obfuscated2 nonce must not open with, read off TDLib's
#  own loop. The two repeated bytes are framing tags and `16 03 01 02` is a TLS
#  ClientHello record; the four verbs are the ones stock MTProxy hands to its
#  HTTP fallback, so a nonce opening with one would be answered as a web request.
#  https://github.com/tdlib/td/blob/d1085f9cebc5a62379991ae1652673954f229c1f/td/mtproto/TcpTransport.cpp#L99-L101
#  https://github.com/TelegramMessenger/MTProxy/blob/f36d8af769ffaeac36978d38c2c0f6d1104c2137/net/net-tcp-rpc-ext-server.c#L1065
_OBFUSCATED2_RESERVED_PREFIXES: Final[Tuple[bytes, ...]] = (
    b"HEAD",
    b"POST",
    b"GET ",
    b"OPTI",
    b"\xdd\xdd\xdd\xdd",
    b"\xee\xee\xee\xee",
    b"\x16\x03\x01\x02",
)

# The 4-byte tag written at nonce[56:60], by which stock MTProxy recognizes the
#  packet framing that follows.
ABRIDGED_OBFUSCATE_TAG: Final[bytes] = b"\xef\xef\xef\xef"
PADDED_INTERMEDIATE_OBFUSCATE_TAG: Final[bytes] = b"\xdd\xdd\xdd\xdd"

_OBFUSCATE_TAG_SIZE: Final[int] = 4

CipherArgs = Tuple[bytes, bytearray, bytearray]

# The schemes `python_socks` dials for us, and its name for each.
_PYTHON_SOCKS_TYPES: Final[dict] = {
    ProxyScheme.SOCKS4: ProxyType.SOCKS4,
    ProxyScheme.SOCKS5: ProxyType.SOCKS5,
    ProxyScheme.HTTP: ProxyType.HTTP,
}

# SOCKS5 replies meaning the proxy itself could not reach the destination:
#  X'03' network unreachable, X'04' host unreachable, X'08' address type not
#  supported. python_socks passes the code through on ProxyError.error_code.
#  https://datatracker.ietf.org/doc/html/rfc1928#section-6
_SOCKS5_NO_ROUTE_REPLIES: Final[frozenset] = frozenset({0x03, 0x04, 0x08})

# SOCKS4 has no IPv6 address type, so python_socks sends an IPv6 literal as a
#  SOCKS4a hostname. A proxy that resolves it (e.g. `ssh -D`) connects fine; one
#  that cannot answers 0x5B (91), "request rejected or failed".
#  https://www.openssh.org/txt/socks4a.protocol
_SOCKS4_REJECTED_REPLY: Final[int] = 0x5B


def _is_ipv6_literal(host: str) -> bool:
    try:
        return isinstance(ipaddress.ip_address(host), ipaddress.IPv6Address)
    except ValueError:
        return False


def generate_obfuscated2_nonce(
    reserved_prefixes: Tuple[bytes, ...] = _OBFUSCATED2_RESERVED_PREFIXES,
) -> bytearray:
    # Avoids fixed prefixes a firewall could use to fingerprint the stream: a
    #  literal 0xef tag byte, common cleartext protocol prefixes, and an
    #  all-zero field.
    while True:
        nonce = bytearray(os.urandom(64))

        if (
            nonce[0] != 0xEF
            and bytes(nonce[:4]) not in reserved_prefixes
            and nonce[4:8] != b"\x00\x00\x00\x00"
        ):
            return nonce


def finalize_obfuscated2_tag(nonce: bytearray, *, encrypt: CipherArgs) -> bytes:
    # Encrypting the whole 64-byte buffer both puts the tag/dc_id bytes already
    #  written at nonce[56:64] onto the wire in obfuscated form and advances the
    #  keystream exactly 64 bytes, so the first real send() continues it rather
    #  than restarting.
    return aes.ctr256_encrypt(bytes(nonce), *encrypt)[56:64]


class Obfuscated2Header(NamedTuple):
    header: bytes
    encrypt: CipherArgs
    decrypt: CipherArgs


def build_obfuscated2_header(
    secret: bytes, *, dc_id: int, obfuscate_tag: bytes
) -> Obfuscated2Header:
    # secret is the bare key - callers strip any 0xDD marker first.
    if len(secret) != OBFUSCATED2_SECRET_SIZE:
        raise ValueError(
            f"obfuscated2: secret must be exactly {OBFUSCATED2_SECRET_SIZE} bytes, "
            f"got {len(secret)}"
        )

    if len(obfuscate_tag) != _OBFUSCATE_TAG_SIZE:
        raise ValueError(
            f"obfuscated2: obfuscate_tag must be exactly {_OBFUSCATE_TAG_SIZE} bytes"
        )

    nonce = generate_obfuscated2_nonce()
    reversed_tail = bytearray(nonce[55:7:-1])

    encrypt_key = hashlib.sha256(bytes(nonce[8:40]) + secret).digest()
    encrypt_iv = bytearray(nonce[40:56])
    decrypt_key = hashlib.sha256(bytes(reversed_tail[0:32]) + secret).digest()
    decrypt_iv = bytearray(reversed_tail[32:48])

    # (iv, state) are mutated in place by every ctr256_{en,de}crypt call, so
    #  these tuples must be reused as-is for the life of the connection.
    encrypt: CipherArgs = (encrypt_key, encrypt_iv, bytearray(1))
    decrypt: CipherArgs = (decrypt_key, decrypt_iv, bytearray(1))

    nonce[56:60] = obfuscate_tag
    nonce[60:62] = dc_id.to_bytes(2, "little", signed=True)
    nonce[56:64] = finalize_obfuscated2_tag(nonce, encrypt=encrypt)

    return Obfuscated2Header(header=bytes(nonce), encrypt=encrypt, decrypt=decrypt)


class TCP:
    TIMEOUT = int(os.environ.get("WZGRAM_TCP_TIMEOUT", 10))
    CONNECT_TIMEOUT = int(os.environ.get("WZGRAM_TCP_CONNECT_TIMEOUT", 600))

    SOCKET_BUFFER = int(os.environ.get("WZGRAM_SOCKET_BUFFER", 0))

    MAX_FRAME_SIZE = 0xFFFFFF * 4

    # Set by a packet-framing subclass safe to use over an obfuscated2 proxy
    #  scheme: the 4-byte tag stock MTProxy uses to recognize the framing that
    #  follows. None means the class has no obfuscated2 story.
    OBFUSCATE_TAG: ClassVar[Optional[bytes]] = None

    def __init__(
        self,
        ipv6: bool = False,
        proxy: Optional[Proxy] = None,
        crypto_executor: Optional[ThreadPoolExecutor] = None,
        loop: Optional[asyncio.AbstractEventLoop] = None,
        dc_id: Optional[int] = None
    ):
        self.ipv6 = ipv6
        self.proxy = proxy
        # Required by every obfuscated2 scheme, classic MTProxy as much as WEB,
        #  because the dc id is one of the fields the obfuscated2 header carries.
        #  Connection passes the already-shifted protocol dc id, not the bare
        #  logical one.
        self.dc_id = dc_id

        self.socket = None

        self.is_connected = False
        self.mid_message = False

        self.reader = None
        self.writer = None
        # the loop that owns ``writer``'s transport, which only that loop can close
        self._io_loop: Optional[asyncio.AbstractEventLoop] = None

        self.lock = asyncio.Lock()

        if loop:
            self.loop = loop
        else:
            try:
                self.loop = asyncio.get_running_loop()
            except RuntimeError:
                self.loop = asyncio.get_event_loop_policy().get_event_loop()

        self.crypto_executor = crypto_executor or get_crypto_executor()

        self._web_carrier: Optional[WebProxyCarrier] = None
        self._records: Optional[FakeTlsRecords] = None
        self._encrypt: Optional[CipherArgs] = None
        self._decrypt: Optional[CipherArgs] = None

    @property
    def is_web_proxy(self) -> bool:
        return isinstance(self.proxy, WebProxy)

    @property
    def opens_with_obfuscated2_header(self) -> bool:
        # Both schemes open the stream with a 64-byte obfuscated2 header that
        #  already carries OBFUSCATE_TAG, so a framing subclass must not send the
        #  bare tag on top of it.
        return isinstance(self.proxy, (WebProxy, MTProxy))

    def _obfuscated2_secret(self, secret: bytes) -> bytes:
        # Returns the bare key, and first checks the three things every
        #  obfuscated2 handshake needs from the transport.
        if self.dc_id is None:
            raise ValueError(
                "An obfuscated2 proxy scheme requires a dc_id, passed through by Connection"
            )

        if not self.OBFUSCATE_TAG:
            raise ValueError(
                f"{type(self).__name__} has no OBFUSCATE_TAG and cannot speak obfuscated2; "
                f"use e.g. TCPAbridged for a plain secret, TCPPaddedIntermediate for dd"
            )

        # A dd or ee secret asks for random padding, and the padded intermediate
        #  transport is the only one that sends any. Connection picks that class
        #  on its own, so reaching this means the transport was built by hand.
        if (
            uses_random_padding(self.proxy)
            and self.OBFUSCATE_TAG != PADDED_INTERMEDIATE_OBFUSCATE_TAG
        ):
            raise ValueError(
                f"this proxy's secret asks for random padding, which {type(self).__name__} "
                f"does not send; use TCPPaddedIntermediate"
            )

        if len(secret) == MARKED_SECRET_SIZE:
            return secret[1:]

        return secret

    def _configure_socket(self, sock: Optional[socket.socket]):
        if sock is None:
            return

        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)

            if TCP.SOCKET_BUFFER > 0:
                for option in (socket.SO_SNDBUF, socket.SO_RCVBUF):
                    if TCP.SOCKET_BUFFER > sock.getsockopt(socket.SOL_SOCKET, option):
                        sock.setsockopt(socket.SOL_SOCKET, option, TCP.SOCKET_BUFFER)
        except OSError:
            pass

    async def _connect_via_direct(self, destination: tuple, family: Optional[int] = None):
        host, port = destination

        if family is None:
            family = socket.AF_INET6 if self.ipv6 else socket.AF_INET

        log.info("Connecting to %s:%s", host, port)

        self.reader, self.writer = await asyncio.open_connection(
            host=host,
            port=port,
            family=family
        )

        self.socket = self.writer.get_extra_info("socket")
        self._configure_socket(self.socket)

    async def _build_socks_proxy(self) -> SocksProxy:
        # Stays async because SocksProxy.__init__ calls asyncio.get_event_loop(),
        #  which raises "There is no current event loop" outside a running one.
        proxy = self.proxy

        if not isinstance(proxy, (SOCKS4Proxy, SOCKS5Proxy, HTTPProxy)):
            raise ValueError(f"{type(proxy).__name__} cannot be dialed as a SOCKS/HTTP proxy")

        # Passing the fields rather than a URL: parse_proxy_url drops a username
        #  that comes without a password, and unquotes both, so a credential
        #  holding `@`, `:` or `%` does not survive the round trip.
        return SocksProxy(
            proxy_type=_PYTHON_SOCKS_TYPES[proxy.scheme],
            host=proxy.hostname,
            port=proxy.port,
            username=proxy.username,
            password=proxy.password
        )

    def _missing_ipv6_route_error(
        self,
        error: Exception,
        destination_host: str,
        destination_port: int
    ) -> Optional[ProxyError]:
        # With ipv6=True every DC address is an IPv6 literal, and through a proxy
        #  the dial is the proxy's: one without an IPv6 route answers a
        #  _SOCKS5_NO_ROUTE_REPLIES code, which otherwise surfaces as a bare
        #  "ProxyError: Network unreachable" naming neither IPv6 nor the flag.
        #  A SOCKS4 proxy that cannot resolve the SOCKS4a IPv6 literal rejects it
        #  the same way.
        proxy = self.proxy

        if not isinstance(error, ProxyError) or not _is_ipv6_literal(destination_host):
            return None

        if isinstance(proxy, SOCKS5Proxy) and error.error_code in _SOCKS5_NO_ROUTE_REPLIES:
            hint = "has no IPv6 route to"
            fix = "build the Client with ipv6=False to reach it over IPv4"
        elif isinstance(proxy, SOCKS4Proxy) and error.error_code == _SOCKS4_REJECTED_REPLY:
            hint = "could not dial, over SOCKS4a (SOCKS4 has no IPv6 address type),"
            fix = "build the Client with ipv6=False, or use a SOCKS5 proxy"
        else:
            return None

        return ProxyError(
            f"the proxy at {proxy.hostname}:{proxy.port} {hint} the DC at "
            f"[{destination_host}]:{destination_port} and answered {error}; {fix}",
            error_code=error.error_code
        )

    async def _connect_via_socks_proxy(self, destination: tuple):
        dest_host, dest_port = destination
        proxy = await self._build_socks_proxy()

        log.info("Connecting to %s:%s via proxy %s", dest_host, dest_port, self.proxy.hostname)

        try:
            sock = await proxy.connect(
                dest_host=dest_host,
                dest_port=dest_port,
                timeout=TCP.CONNECT_TIMEOUT
            )
        except Exception as e:
            ipv6_route_error = self._missing_ipv6_route_error(e, dest_host, dest_port)

            if ipv6_route_error is None:
                raise

            raise ipv6_route_error from e

        self.socket = sock
        self._configure_socket(sock)

        self.reader, self.writer = await asyncio.open_connection(sock=sock)

    async def _connect_via_mtproxy(self):
        mtproxy: MTProxy = self.proxy

        bare_secret = self._obfuscated2_secret(mtproxy.secret)

        # The proxy sits at its own address, unrelated to the DC address
        #  self.ipv6 was derived from, so let getaddrinfo pick the family it
        #  actually has.
        await self._connect_via_direct((mtproxy.hostname, mtproxy.port), family=socket.AF_UNSPEC)

        built = build_obfuscated2_header(
            bare_secret, dc_id=self.dc_id, obfuscate_tag=self.OBFUSCATE_TAG
        )

        if mtproxy.sni_hostname is None:
            # Written straight to the socket: self.send() is the framing
            #  subclass's override, and TCP.send() would encrypt the header under
            #  the very keys the header is delivering.
            self.writer.write(built.header)
            await self.writer.drain()
        else:
            await self._greet_fake_tls_proxy(domain=mtproxy.sni_hostname, secret=bare_secret)
            self._records = FakeTlsRecords(self._recv_from_socket, prologue=built.header)

        self._encrypt = built.encrypt
        self._decrypt = built.decrypt

    async def _greet_fake_tls_proxy(self, *, domain: str, secret: bytes):
        # The local clock, where TDLib uses one corrected against the server: the
        #  correction lives in Session, which does not exist yet at connect time.
        #  A proxy accepts a skew of hours, so this only matters on a broken clock.
        hello = faketls.build_client_hello(
            domain=domain,
            secret=secret,
            unix_time=int(time.time())
        )

        log.info("Greeting the fake-TLS MTProxy as %s", domain)

        self.writer.write(hello.record)
        await self.writer.drain()

        response = await self._read_greeting_response()

        if not faketls.server_hello_is_authentic(
            response, secret=secret, client_random=hello.random
        ):
            raise OSError(
                f"fake-TLS: {domain} answered the greeting without knowing the proxy secret"
            )

        log.info("Fake-TLS greeting answered")

    async def _read_greeting_response(self) -> bytes:
        response = bytearray()

        for prefix in GREETING_RESPONSE_PREFIXES:
            head = await self._recv_from_socket(len(prefix) + RECORD_LENGTH_SIZE)

            if head is None or head[:len(prefix)] != prefix:
                raise OSError("fake-TLS: the greeting was not answered with a ServerHello")

            body = await self._recv_from_socket(int.from_bytes(head[-RECORD_LENGTH_SIZE:], "big"))

            if body is None:
                raise OSError("fake-TLS: the connection closed inside the ServerHello")

            response += head + body

        # Hashed exactly as it arrived, both segments together, the way TDLib
        #  hashes the span it consumed.
        return bytes(response)

    async def _connect_via_web_proxy(self):
        web_proxy: WebProxy = self.proxy

        bare_secret = self._obfuscated2_secret(web_proxy.secret)

        log.info("Connecting to WEB proxy relay %s (dc_id=%s)", web_proxy.hostname, self.dc_id)

        carrier = WebProxyCarrier(web_proxy.hostname, secret=web_proxy.secret)
        self._web_carrier = carrier

        try:
            await carrier.start()
        except WebCarrierError as e:
            self._web_carrier = None
            await carrier.close()
            raise OSError(e) from e

        built = build_obfuscated2_header(
            bare_secret, dc_id=self.dc_id, obfuscate_tag=self.OBFUSCATE_TAG
        )
        self._encrypt = built.encrypt
        self._decrypt = built.decrypt

        try:
            await carrier.send(built.header)
        except WebCarrierError as e:
            self._web_carrier = None
            await carrier.close()
            raise OSError(e) from e

        log.info("WEB proxy carrier established")

    async def _connect(self, destination: tuple):
        if self.is_web_proxy:
            await self._connect_via_web_proxy()
        elif isinstance(self.proxy, MTProxy):
            await self._connect_via_mtproxy()
        elif self.proxy is not None:
            await self._connect_via_socks_proxy(destination)
        else:
            await self._connect_via_direct(destination)

    async def connect(self, address: tuple):
        # Every step of the WEB handshake is already bounded by the carrier's own
        #  timeouts, and they add up past what an outer guard would allow, so one
        #  here could only cut a working handshake short.
        if self.is_web_proxy:
            await self._connect(address)
            self.is_connected = True

            return

        self._io_loop = asyncio.get_running_loop()

        try:
            await asyncio.wait_for(self._connect(address), TCP.CONNECT_TIMEOUT)
        except asyncio.TimeoutError:
            raise TimeoutError("Connection timed out")

        self.is_connected = True

    async def close(self):
        self.is_connected = False

        if self._web_carrier is not None:
            carrier, self._web_carrier = self._web_carrier, None

            try:
                await carrier.close()
            except Exception as e:
                log.info("WEB proxy close exception: %s %s", type(e).__name__, e)

            return

        try:
            if self.writer is not None and self._io_loop not in (None, asyncio.get_running_loop()):
                self._drop_foreign_transport()
            elif self.writer is not None:
                self.writer.close()
                await asyncio.wait_for(self.writer.wait_closed(), TCP.TIMEOUT)
            elif self.socket is not None:
                self.socket.close()
        except Exception as e:
            log.info("Close exception: %s %s", type(e).__name__, e)

    def _drop_foreign_transport(self):
        """End a connection opened on a loop other than the running one.

        A client started on one ``asyncio.run`` and stopped on the next finds its
        transport on a loop that is closed by then: closing it there raised "Event
        loop is closed" and left the socket open. The socket is shut down right
        here; the transport itself is closed by its own loop if that ever runs
        again, or released with this object otherwise.
        """
        sock = self.writer.get_extra_info("socket")

        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

        if not self._io_loop.is_closed():
            self._io_loop.call_soon_threadsafe(self.writer.close)

    async def send(self, data: bytes):
        async with self.lock:
            if not self.is_connected:
                raise OSError("Connection closed")

            # Checked before the keystream advances: a send that encrypted and
            #  then found nothing to write to would desync the stream for good.
            if self._web_carrier is None and self.writer is None:
                raise OSError("Connection closed")

            if self._encrypt is not None:
                data = aes.ctr256_encrypt(data, *self._encrypt)

            try:
                if self._web_carrier is not None:
                    await self._web_carrier.send(data)
                else:
                    if self._records is not None:
                        data = self._records.wrap(data)

                    self.writer.write(data)
                    await self.writer.drain()
            except Exception as e:
                log.info("Send exception: %s %s", type(e).__name__, e)
                raise OSError(e)

    async def recv(self, length: int = 0):
        if length <= 0:
            return b""

        if length > TCP.MAX_FRAME_SIZE:
            raise OSError(f"Frame of {length} bytes exceeds the {TCP.MAX_FRAME_SIZE} byte limit")

        if self._web_carrier is not None:
            data = await self._web_carrier.recv(length)
        elif self._records is not None:
            data = await self._records.recv(length)
        else:
            data = await self._recv_from_socket(length)

        if data is None:
            return None

        if self._decrypt is not None:
            data = aes.ctr256_decrypt(data, *self._decrypt)

        return data

    async def _recv_from_socket(self, length: int):
        if length <= 0:
            return b""

        if self.reader is None:
            return None

        chunks = []
        received = 0

        while received < length:
            try:
                chunk = await asyncio.wait_for(
                    self.reader.read(length - received),
                    TCP.TIMEOUT
                )
            except asyncio.TimeoutError:
                if received or self.mid_message:
                    raise OSError("Connection desynchronised mid-message")

                raise TimeoutError("Socket read timed out")
            except OSError:
                return None

            if not chunk:
                return None

            chunks.append(chunk)
            received += len(chunk)
            self.mid_message = True

        return chunks[0] if len(chunks) == 1 else b"".join(chunks)
