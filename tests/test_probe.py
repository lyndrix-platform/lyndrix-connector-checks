"""One check against local servers: what counts as reachable, what the result says, what is never requested."""

import asyncio
import time

import pytest

from app.logic.probe import USER_AGENT, probe
from tests.support.resolver import FakeResolver
from tests.support.servers import (
    BODY_MARKER,
    HEADER_MARKER,
    LocalServer,
    free_port,
    have_openssl,
    self_signed_server_context,
)

NAME = "target.example"


@pytest.fixture()
def resolver():
    return FakeResolver({NAME: ["127.0.0.1"]})


def url_of(server: LocalServer, path: str = "/") -> str:
    return f"http://{NAME}:{server.port}{path}"


@pytest.mark.parametrize("status", [200, 204, 301, 401, 403, 404, 499])
async def test_any_answer_below_500_is_reachable(server, resolver, status):
    server.default_status = status
    result = await probe(url_of(server), False, resolver=resolver)
    assert result.ok is True and result.detail is None
    assert isinstance(result.ms, int) and result.ms >= 0


@pytest.mark.parametrize("status", [500, 502, 503, 599])
async def test_a_server_error_is_not_reachable(server, resolver, status):
    server.default_status = status
    result = await probe(url_of(server), False, resolver=resolver)
    assert (result.ok, result.ms, result.detail) == (False, None, "http_5xx")


async def test_a_redirect_is_reachable_and_never_followed(server, resolver):
    elsewhere = await LocalServer().start()
    try:
        server.routes["/go"] = (302, {"Location": f"http://127.0.0.1:{elsewhere.port}/{HEADER_MARKER}"}, "")
        result = await probe(url_of(server, "/go"), False, resolver=resolver)
        await asyncio.sleep(0.1)
        assert result.ok is True
        assert elsewhere.requests == [], "the Location target must never be requested"
        assert server.request_paths == ["/go"]
    finally:
        await elsewhere.stop()


async def test_a_refused_port(resolver):
    result = await probe(f"http://{NAME}:{free_port()}/", False, resolver=resolver)
    assert (result.ok, result.detail) == (False, "refused")


async def test_a_silent_server_times_out_within_the_deadline(server, resolver):
    server.silent = True
    started = time.monotonic()
    result = await probe(url_of(server), False, resolver=resolver, timeout=0.4)
    assert (result.ok, result.detail) == (False, "timeout")
    assert time.monotonic() - started < 1.5


async def test_an_unknown_name_is_dns(resolver):
    result = await probe("http://nothing.example:81/", False, resolver=resolver)
    assert (result.ok, result.detail) == (False, "dns")


async def test_an_answer_that_is_not_http_is_a_protocol_failure(server, resolver):
    server.garbage = b"SSH-2.0-test\r\n"
    assert (await probe(url_of(server), False, resolver=resolver)).detail == "protocol"
    server.garbage = b"HTTP/1.1 200 " + b"x" * 5000 + b"\r\n"
    assert (await probe(url_of(server), False, resolver=resolver)).detail == "protocol"


async def test_the_request_is_a_plain_get_and_nothing_else(server, resolver, monkeypatch):
    for variable in ("HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy", "ALL_PROXY"):
        monkeypatch.setenv(variable, f"http://127.0.0.1:{free_port()}")  # nothing listens there
    result = await probe(url_of(server, "/health?probe=1"), False, resolver=resolver)
    assert result.ok is True, "a proxy from the environment is never used"
    request = server.requests[0]
    lines = request.split("\r\n")
    assert lines[0] == "GET /health?probe=1 HTTP/1.1"
    headers = {line.split(":", 1)[0].lower(): line.split(":", 1)[1].strip() for line in lines[1:] if line}
    assert headers == {
        "host": f"{NAME}:{server.port}",
        "user-agent": USER_AGENT,
        "accept": "*/*",
        "connection": "close",
    }
    assert request.endswith("\r\n\r\n"), "no body"


async def test_the_result_carries_nothing_of_the_answer_or_the_address(server, resolver):
    server.routes["/p"] = (200, {"X-Marker": HEADER_MARKER, "Set-Cookie": "a=b"}, BODY_MARKER)
    ok = await probe(url_of(server, "/p"), False, resolver=resolver)
    server.routes["/q"] = (503, {"X-Marker": HEADER_MARKER}, BODY_MARKER)
    failed = await probe(url_of(server, "/q"), False, resolver=resolver)
    for result in (ok, failed):
        text = repr(result)
        assert BODY_MARKER not in text and HEADER_MARKER not in text and NAME not in text and "/q" not in text


# ── TLS ──────────────────────────────────────────────────────────────────────

needs_openssl = pytest.mark.skipif(
    not have_openssl(), reason="the openssl command line tool is needed for a certificate"
)


@needs_openssl
async def test_tls_failure_with_verification_on_and_success_with_it_off():
    secure = await LocalServer(tls=self_signed_server_context()).start()
    try:
        resolver = FakeResolver({"localhost": ["127.0.0.1"]})
        url = f"https://localhost:{secure.port}/"
        verified = await probe(url, True, resolver=resolver)
        assert (verified.ok, verified.detail) == (False, "tls"), "self-signed certificate: not trusted"
        relaxed = await probe(url, False, resolver=resolver)
        assert relaxed.ok is True, "verify_tls off (the default) accepts it"
        assert len(secure.requests) == 1, "the verified attempt never sent a request"
    finally:
        await secure.stop()


async def test_https_against_a_plain_http_server_is_a_tls_failure(server, resolver):
    server.eager = b"HTTP/1.1 400 Bad Request\r\n\r\n"
    result = await probe(f"https://{NAME}:{server.port}/", False, resolver=resolver)
    assert (result.ok, result.detail) == (False, "tls")
    assert server.requests == []


# ── The address guard at probe time ──────────────────────────────────────────


@pytest.mark.parametrize(
    "address", ["169.254.169.254", "169.254.0.1", "fe80::1", "::ffff:169.254.169.254", "0.0.0.0", "::"]
)
async def test_a_forbidden_address_is_refused_at_probe_time(address):
    resolver = FakeResolver({NAME: [address]})
    result = await probe(f"http://{NAME}:80/", False, resolver=resolver)
    assert (result.ok, result.detail) == (False, "blocked")


async def test_a_name_that_resolves_to_a_forbidden_address_among_good_ones_is_refused(server):
    resolver = FakeResolver({NAME: ["127.0.0.1", "169.254.169.254"]})
    result = await probe(url_of(server), False, resolver=resolver)
    assert result.detail == "blocked" and server.requests == []


async def test_dns_rebinding_between_two_checks_is_caught(server, resolver):
    assert (await probe(url_of(server), False, resolver=resolver)).ok is True
    resolver.mapping[NAME] = ["169.254.169.254"]
    result = await probe(url_of(server), False, resolver=resolver)
    assert result.detail == "blocked"
    assert len(server.requests) == 1


@pytest.mark.parametrize("url", ["http://169.254.169.254/latest/meta-data/", "http://[fe80::1]/", "http://0.0.0.0:80/"])
async def test_a_forbidden_literal_is_refused_without_a_lookup(url):
    resolver = FakeResolver()
    assert (await probe(url, False, resolver=resolver)).detail == "blocked"
    assert resolver.lookups == []


async def test_loopback_and_private_literals_are_allowed(server):
    """Checking internal servers is the purpose: loopback is requested like any other address."""
    result = await probe(f"http://127.0.0.1:{server.port}/", False, resolver=FakeResolver())
    assert result.ok is True


@pytest.mark.parametrize(
    "url", ["ftp://x.example/", "file:///etc/passwd", "http://u:p@x.example/", "http://x.example/#f"]
)
async def test_a_url_that_is_not_acceptable_is_never_requested(url):
    resolver = FakeResolver({"x.example": ["127.0.0.1"]})
    result = await probe(url, False, resolver=resolver)
    assert result.ok is False and resolver.lookups == []
