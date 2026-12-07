"""The address validation and the forbidden-address rule."""

import pytest

from app.model.urls import AddressRefused, UrlError, forbidden_address, normalize_target_url


@pytest.mark.parametrize(
    "url",
    [
        "http://server.example",
        "https://server.example:8443/health",
        "http://192.0.2.10:8080/status?full=1",
        "http://[2001:db8::1]:8080/",
        "http://10.0.0.5/",
        "http://127.0.0.1:9000/",
        "  http://server.example/  ",
    ],
)
def test_acceptable_addresses(url):
    assert normalize_target_url(url) == url.strip()


@pytest.mark.parametrize(
    ("url", "fragment"),
    [
        ("", "required"),
        (None, "required"),
        (42, "required"),
        ("ftp://server.example/", "http://"),
        ("file:///etc/passwd", "http://"),
        ("javascript:alert(1)", "http://"),
        ("//server.example/", "http://"),
        ("server.example", "http://"),
        ("http://", "no host"),
        ("http://user:pass@server.example/", "credentials"),
        ("http://user@server.example/", "credentials"),
        ("http://server.example/#frag", "fragment"),
        ("http://server.example/#", "fragment"),
        ("http://server.example:0/", "port"),
        ("http://server.example:99999/", "malformed"),
        ("http://server.example/a b", "ASCII"),
        ("http://server.example/\r\nX-Injected: 1", "ASCII"),
        ("http://server.example/\x00", "ASCII"),
        ("http://sérver.example/", "ASCII"),
        ("http://server.example\\@evil.example/", "backslash"),
        ("http://-bad.example/", "malformed"),
        ("http://bad!host.example/", "malformed"),
        ("http://" + "a" * 600 + ".example/", "longer"),
    ],
)
def test_refused_addresses(url, fragment):
    with pytest.raises(UrlError) as caught:
        normalize_target_url(url)
    assert fragment in str(caught.value)


@pytest.mark.parametrize(
    "url",
    ["http://169.254.169.254/latest/", "http://169.254.0.1/", "http://[fe80::1]/", "http://0.0.0.0/", "http://[::]/"],
)
def test_forbidden_literals_are_refused_as_such(url):
    with pytest.raises(AddressRefused):
        normalize_target_url(url)


@pytest.mark.parametrize(
    ("address", "why"),
    [
        ("169.254.169.254", "link_local"),
        ("169.254.0.1", "link_local"),
        ("fe80::1", "link_local"),
        ("fe80::1%eth0", "link_local"),
        ("febf::1", "link_local"),
        ("::ffff:169.254.169.254", "link_local"),
        ("0.0.0.0", "unspecified"),
        ("::", "unspecified"),
        ("::ffff:0.0.0.0", "unspecified"),
        ("not an address", "invalid"),
    ],
)
def test_forbidden_addresses(address, why):
    assert forbidden_address(address) == why


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "::1",
        "10.0.0.9",
        "172.16.0.9",
        "192.168.1.1",
        "192.0.2.7",
        "100.64.0.1",
        "fd00::1",
        "2001:db8::5",
        "::ffff:10.0.0.1",
    ],
)
def test_loopback_and_private_ranges_stay_allowed(address):
    assert forbidden_address(address) is None
