"""Local HTTP(S) servers that record what reaches them. Everything listens on 127.0.0.1 only.

``LocalServer`` answers from a table (path → status, headers, body), can stay silent (timeout tests), answers a
fixed status line for every request, and can speak TLS with a throw-away self-signed certificate made by the
``openssl`` command line tool (tests that need it skip when the tool is missing).
"""

from __future__ import annotations

import asyncio
import shutil
import ssl
import subprocess
import tempfile
from pathlib import Path

BODY_MARKER = "BODY-MARKER-0001"  # sits in every body, header and redirect target: it must never leave the probe
HEADER_MARKER = "HEADER-MARKER-0002"


class LocalServer:
    def __init__(self, *, tls: ssl.SSLContext | None = None) -> None:
        self.routes: dict[str, tuple[int, dict[str, str], str]] = {}
        self.default_status = 200
        self.silent = False
        self.garbage: bytes | None = None
        self.eager: bytes | None = None  # written the moment a client connects, like a server that dislikes TLS
        self.requests: list[str] = []
        self._tls = tls
        self._server: asyncio.Server | None = None
        self._writers: set[asyncio.StreamWriter] = set()
        self.port = 0

    @property
    def host(self) -> str:
        return "127.0.0.1"

    @property
    def url(self) -> str:
        return f"{'https' if self._tls else 'http'}://127.0.0.1:{self.port}"

    @property
    def request_paths(self) -> list[str]:
        return [request.split(" ", 2)[1] for request in self.requests if request]

    async def start(self) -> LocalServer:
        self._server = await asyncio.start_server(self._serve, "127.0.0.1", 0, ssl=self._tls)
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            for writer in list(self._writers):
                writer.close()
            await self._server.wait_closed()

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._writers.add(writer)
        try:
            if self.eager is not None:
                writer.write(self.eager)
                await writer.drain()
                return
            head = await reader.readuntil(b"\r\n\r\n")
            text = head.decode("latin-1")
            self.requests.append(text)
            if self.silent:
                await asyncio.sleep(30)
                return
            if self.garbage is not None:
                writer.write(self.garbage)
            else:
                path = text.split(" ", 2)[1]
                status, headers, body = self.routes.get(
                    path, (self.default_status, {"X-Marker": HEADER_MARKER}, BODY_MARKER)
                )
                lines = [f"HTTP/1.1 {status} Test", f"Content-Length: {len(body)}", "Connection: close"]
                lines += [f"{key}: {value}" for key, value in headers.items()]
                writer.write(("\r\n".join(lines) + "\r\n\r\n" + body).encode("latin-1"))
            await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError, ssl.SSLError, asyncio.CancelledError):
            pass
        finally:
            self._writers.discard(writer)
            writer.close()


def have_openssl() -> bool:
    return shutil.which("openssl") is not None


def self_signed_server_context() -> ssl.SSLContext:
    """A server context with a fresh self-signed certificate for ``localhost`` (nothing is written outside a
    temporary directory that is removed at once)."""
    with tempfile.TemporaryDirectory() as tmp:
        key, cert = Path(tmp, "key.pem"), Path(tmp, "cert.pem")
        subprocess.run(  # noqa: S603 - fixed arguments, a test helper
            [
                "openssl",
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-days",
                "2",
                "-keyout",
                str(key),
                "-out",
                str(cert),
                "-subj",
                "/CN=localhost",
                "-addext",
                "subjectAltName=DNS:localhost,IP:127.0.0.1",
            ],
            check=True,
            capture_output=True,
        )
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(str(cert), str(key))
    return context


def free_port() -> int:
    """A port nothing listens on (bound and released at once)."""
    import socket

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]
