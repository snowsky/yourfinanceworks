"""Customer-supplied webhook URLs: public targets only, no redirects, no body read-back."""
from __future__ import annotations

import asyncio
import socket
from types import SimpleNamespace

import pytest

from core.utils import outbound_url as ou
from core.utils.outbound_url import (
    assert_public_webhook_url,
    check_webhook_url_syntax,
    resolve_public_webhook_target,
)


def run(coro):
    return asyncio.run(coro)


REFUSED = [
    "http://169.254.169.254/latest/meta-data/",   # cloud metadata
    "http://127.0.0.1:8000/api/v1/x",
    "http://[::1]/",
    "http://[::ffff:127.0.0.1]/",                 # IPv4-mapped loopback
    "http://10.0.0.5/hook",
    "http://192.168.1.10/hook",
    "http://172.16.0.1/",
    "http://100.64.0.1/",                         # carrier-grade NAT
    "http://localhost/hook",
    "http://api:8000/",                           # internal docker service name
    "http://postgres-master/",
    "https://db.internal/",
    "https://printer.local/",
    "https://user:secret@example.com/hook",       # embedded credentials
    "ftp://example.com/x",
    "file:///etc/passwd",
    "gopher://example.com/",
    "https://",
    "not a url",
]


@pytest.mark.parametrize("url", REFUSED)
def test_syntax_check_refuses_non_public_or_malformed_urls(url):
    with pytest.raises(ValueError):
        check_webhook_url_syntax(url)


def test_public_urls_and_blank_pass():
    assert check_webhook_url_syntax(" https://hooks.example.com/a?b=1 ") == "https://hooks.example.com/a?b=1"
    assert check_webhook_url_syntax("http://8.8.8.8/x") == "http://8.8.8.8/x"
    assert check_webhook_url_syntax(None) is None
    assert check_webhook_url_syntax("   ") is None


def test_private_hosts_can_be_allowed_explicitly(monkeypatch):
    monkeypatch.setenv("OUTBOUND_WEBHOOKS_ALLOW_PRIVATE", "true")
    assert check_webhook_url_syntax("http://10.0.0.5/hook")
    assert check_webhook_url_syntax("http://api:8000/")


def _resolver(addresses):
    def fake(host, port, type=0, **k):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port)) for a in addresses]
    return fake


def test_a_public_name_that_resolves_to_a_private_address_is_refused(monkeypatch):
    monkeypatch.setattr(ou.socket, "getaddrinfo", _resolver(["10.1.2.3"]))
    with pytest.raises(ValueError):
        run(assert_public_webhook_url("https://rebind.example.com/hook"))
    # one private address among public ones is enough to refuse
    monkeypatch.setattr(ou.socket, "getaddrinfo", _resolver(["93.184.216.34", "127.0.0.1"]))
    with pytest.raises(ValueError):
        run(assert_public_webhook_url("https://mixed.example.com/hook"))


def test_a_public_name_that_resolves_publicly_passes(monkeypatch):
    monkeypatch.setattr(ou.socket, "getaddrinfo", _resolver(["93.184.216.34"]))
    assert run(assert_public_webhook_url("https://hooks.example.com/x")) == "https://hooks.example.com/x"


# ── schemas validate on save ────────────────────────────────────────────────


def test_api_client_schemas_refuse_internal_webhook_urls():
    from core.schemas.api_schemas import APIClientUpdateRequest, APIKeyCreateRequest

    base = dict(client_name="c", allowed_document_types=["invoice"])
    with pytest.raises(ValueError):
        APIKeyCreateRequest(webhook_url="http://169.254.169.254/", **base)
    with pytest.raises(ValueError):
        APIClientUpdateRequest(webhook_url="http://api:8000/x")
    assert APIKeyCreateRequest(webhook_url="https://hooks.example.com/x", **base).webhook_url
    assert APIKeyCreateRequest(**base).webhook_url is None


# ── senders refuse before any network call ──────────────────────────────────


def test_batch_webhook_sender_refuses_internal_urls_without_connecting(monkeypatch):
    from core.services import webhook_notification_service as wns

    class _Boom:
        def __init__(self, *a, **k):
            raise AssertionError("must not open a connection")

    monkeypatch.setattr(wns.aiohttp, "ClientSession", _Boom)
    svc = wns.WebhookNotificationService()
    with pytest.raises(Exception) as exc:
        run(svc._send_webhook_request("http://169.254.169.254/latest", {"a": 1}, 1))
    assert "rejected" in str(exc.value)


def test_batch_webhook_does_not_follow_redirects_or_return_the_body(monkeypatch):
    from core.services import webhook_notification_service as wns

    monkeypatch.setattr(ou.socket, "getaddrinfo", _resolver(["93.184.216.34"]))
    seen = {}
    session_kwargs = {}

    class _Resp:
        status = 200

        async def text(self):  # would be the read-back channel
            raise AssertionError("response body must not be read")

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    class _Session:
        def __init__(self, *a, **k):
            session_kwargs.update(k)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            connector = session_kwargs.get("connector")
            if connector is not None:
                await connector.close()
            return False

        def post(self, url, **kwargs):
            seen.update(kwargs)
            seen["url"] = url
            return _Resp()

    monkeypatch.setattr(wns.aiohttp, "ClientSession", _Session)
    out = run(wns.WebhookNotificationService()._send_webhook_request("https://hooks.example.com/x", {}, 1))
    assert seen["allow_redirects"] is False
    # the session must be built with the pinned connector, or rebinding protection is gone
    assert session_kwargs["connector"] is not None
    assert seen["url"] == "https://hooks.example.com/x"
    assert out["success"] is True and out["response"] is None


def test_redirect_responses_count_as_failure(monkeypatch):
    from core.services import webhook_notification_service as wns

    monkeypatch.setattr(ou.socket, "getaddrinfo", _resolver(["93.184.216.34"]))

    class _Resp:
        status = 302

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    class _Session:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        def post(self, url, **kwargs):
            return _Resp()

    monkeypatch.setattr(wns.aiohttp, "ClientSession", _Session)
    with pytest.raises(Exception) as exc:
        run(wns.WebhookNotificationService()._send_webhook_request("https://hooks.example.com/x", {}, 1))
    assert "302" in str(exc.value)


def test_api_client_webhook_sender_refuses_internal_urls_without_connecting(monkeypatch):
    from core.services import external_api_auth_service as eas

    class _Boom:
        def __init__(self, *a, **k):
            raise AssertionError("must not open a connection")

    monkeypatch.setattr(eas.httpx, "AsyncClient", _Boom)
    svc = eas.ExternalAPIAuthService.__new__(eas.ExternalAPIAuthService)
    ok = run(svc.send_webhook_notification("http://127.0.0.1:8000/x", None, "evt", {"a": 1}))
    assert ok is False


# ── connections are pinned to the validated addresses ───────────────────────


def test_aiohttp_connector_can_only_resolve_to_the_validated_addresses(monkeypatch):
    monkeypatch.setattr(ou.socket, "getaddrinfo", _resolver(["93.184.216.34"]))

    async def scenario():
        target = await resolve_public_webhook_target("https://hooks.example.com/x")
        assert target.addresses == ("93.184.216.34",)
        connector = target.aiohttp_connector()  # must be built inside a running loop
        try:
            # DNS now "changes" to an internal address: the connector must not see it
            monkeypatch.setattr(ou.socket, "getaddrinfo", _resolver(["127.0.0.1"]))
            results = await connector._resolver.resolve("hooks.example.com", 443)
            assert [r["host"] for r in results] == ["93.184.216.34"]
            # the original name is kept so TLS still verifies the certificate against it
            assert all(r["hostname"] == "hooks.example.com" for r in results)
        finally:
            await connector.close()

    run(scenario())


def test_httpx_request_goes_to_the_validated_address_with_the_original_host(monkeypatch):
    monkeypatch.setattr(ou.socket, "getaddrinfo", _resolver(["93.184.216.34"]))
    target = run(resolve_public_webhook_target("https://hooks.example.com/path?a=1"))
    url, headers, extensions = target.httpx_request()
    assert url == "https://93.184.216.34/path?a=1"
    assert headers == {"Host": "hooks.example.com"}
    assert extensions == {"sni_hostname": "hooks.example.com"}

    monkeypatch.setattr(ou.socket, "getaddrinfo", _resolver(["2606:4700::1111"]))
    target = run(resolve_public_webhook_target("http://hooks.example.com:8080/x"))
    url, headers, _ = target.httpx_request()
    assert url == "http://[2606:4700::1111]:8080/x" and headers["Host"] == "hooks.example.com:8080"


def test_literal_public_ip_and_private_opt_in_need_no_pinning(monkeypatch):
    target = run(resolve_public_webhook_target("http://8.8.8.8/x"))
    assert target.addresses == () and target.aiohttp_connector() is None  # no connector needed
    monkeypatch.setenv("OUTBOUND_WEBHOOKS_ALLOW_PRIVATE", "true")
    target = run(resolve_public_webhook_target("http://api:8000/x"))
    assert target.addresses == () and target.httpx_request() == ("http://api:8000/x", {}, {})


def test_httpx_sender_falls_back_to_the_next_validated_address(monkeypatch):
    import httpx
    from core.services import external_api_auth_service as eas

    monkeypatch.setattr(ou.socket, "getaddrinfo", _resolver(["93.184.216.34", "93.184.216.35"]))
    tried = []

    client_kwargs = {}

    class _Client:
        def __init__(self, *a, **k):
            client_kwargs.update(k)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, **kwargs):
            tried.append((url, kwargs["headers"]["Host"], kwargs["extensions"]["sni_hostname"]))
            if "93.184.216.34" in url:
                raise httpx.ConnectError("unreachable")
            return SimpleNamespace(status_code=204)

    monkeypatch.setattr(eas.httpx, "AsyncClient", _Client)
    svc = eas.ExternalAPIAuthService.__new__(eas.ExternalAPIAuthService)
    assert run(svc.send_webhook_notification("https://hooks.example.com/x", None, "evt", {})) is True
    assert [t[0] for t in tried] == ["https://93.184.216.34/x", "https://93.184.216.35/x"]
    assert all(t[1:] == ("hooks.example.com", "hooks.example.com") for t in tried)
    assert client_kwargs["trust_env"] is False and client_kwargs["follow_redirects"] is False


def test_a_stalled_dns_lookup_is_cut_off(monkeypatch):
    import time

    monkeypatch.setattr(ou, "RESOLVE_TIMEOUT_SECONDS", 0.2)

    def slow(host, port, type=0, **k):
        time.sleep(1.0)
        return []

    monkeypatch.setattr(ou.socket, "getaddrinfo", slow)
    async def scenario():
        started = time.monotonic()
        with pytest.raises(ValueError):
            await resolve_public_webhook_target("https://slow.example.com/x")
        return time.monotonic() - started

    # measured inside the coroutine: asyncio.run itself waits for the stuck worker
    # thread when it shuts down
    assert run(scenario()) < 0.9  # gave up at the deadline, not after the lookup


def test_internationalized_host_names_use_one_ascii_form_everywhere(monkeypatch):
    seen = {}

    def fake(host, port, type=0, **k):
        seen["host"] = host
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(ou.socket, "getaddrinfo", fake)
    target = run(resolve_public_webhook_target("https://bücher.de/hook"))
    assert seen["host"] == "xn--bcher-kva.de"
    assert target.url == "https://xn--bcher-kva.de/hook"  # clients get the ASCII form
    url, headers, extensions = target.httpx_request()
    assert url == "https://93.184.216.34/hook"
    assert headers == {"Host": "xn--bcher-kva.de"} and extensions == {"sni_hostname": "xn--bcher-kva.de"}
    # and the Host header really can be put on an httpx request
    import httpx
    httpx.Request("POST", url, headers=headers, extensions=extensions)


LOOKALIKES = [
    "http://１２７.０.０.１:8000/hook",        # fullwidth digits -> 127.0.0.1 in some parsers
    "http://１６９.２５４.１６９.２５４/",
    "http://ｌｏｃａｌｈｏｓｔ/hook",           # fullwidth "localhost"
    "http://127。0。0。1/",                     # ideographic full stops
]


@pytest.mark.parametrize("url", LOOKALIKES)
def test_look_alike_spellings_of_internal_hosts_are_refused(url):
    with pytest.raises(ValueError):
        check_webhook_url_syntax(url)
    with pytest.raises(ValueError):
        run(resolve_public_webhook_target(url))


def test_sharp_s_uses_idna_2008_like_the_http_clients(monkeypatch):
    seen = {}

    def fake(host, port, type=0, **k):
        seen["host"] = host
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(ou.socket, "getaddrinfo", fake)
    target = run(resolve_public_webhook_target("https://faß.de/hook"))
    assert seen["host"] == "xn--fa-hia.de"  # not "fass.de"
    assert target.url == "https://xn--fa-hia.de/hook"
    assert target.httpx_request()[1] == {"Host": "xn--fa-hia.de"}


def test_non_ascii_host_keeps_its_port_in_the_rewritten_url(monkeypatch):
    monkeypatch.setattr(ou.socket, "getaddrinfo", _resolver(["93.184.216.34"]))
    assert check_webhook_url_syntax("https://bücher.de:8443/a?b=1") == "https://xn--bcher-kva.de:8443/a?b=1"


def test_a_literal_address_is_rechecked_at_resolve_time(monkeypatch):
    # even if the syntax check were skipped or bypassed, the resolve step refuses it
    monkeypatch.setattr(ou, "check_webhook_url_syntax", lambda u: u)
    with pytest.raises(ValueError):
        run(resolve_public_webhook_target("http://127.0.0.1:8000/x"))


NAT64_AND_TUNNELS = [
    "http://[64:ff9b::a9fe:a9fe]/latest/meta-data/",   # NAT64 -> 169.254.169.254
    "http://[64:ff9b::7f00:1]/",                       # NAT64 -> 127.0.0.1
    "http://[64:ff9b:1::a00:1]/",                      # local-use NAT64 -> 10.0.0.1
    "http://[2002:7f00:1::]/",                         # 6to4 -> 127.0.0.1
    "http://[::127.0.0.1]/",                           # IPv4-compatible
    "http://[::ffff:0:7f00:1]/",                       # SIIT-translated 127.0.0.1
    "http://[100::1]/",                                # discard-only
    "http://[fc00::1]/",                               # unique local
    "http://[2001:0:4136:e378:8000:63bf:3fff:fdd2]/",  # Teredo
]


@pytest.mark.parametrize("url", NAT64_AND_TUNNELS)
def test_ipv6_translation_ranges_are_refused(url):
    with pytest.raises(ValueError):
        check_webhook_url_syntax(url)


def test_a_dns_answer_in_a_translation_range_is_refused(monkeypatch):
    monkeypatch.setattr(ou.socket, "getaddrinfo", _resolver(["64:ff9b::a9fe:a9fe"]))
    with pytest.raises(ValueError):
        run(resolve_public_webhook_target("https://nat64.example.com/hook"))


def test_public_ipv6_literal_still_passes():
    assert check_webhook_url_syntax("https://[2606:4700:4700::1111]/hook")


ODD_HOSTS = [
    "http://127.0.0.1\\.evil.com/",
    "http://exa mple.com/",
    "http://evil.com\\@example.com/",
    "http://a_b!c.example.com/",
    "http://-bad.example.com/",
    "https://example.com:0/hook",
]


@pytest.mark.parametrize("url", ODD_HOSTS)
def test_odd_host_characters_and_port_zero_are_refused(url):
    with pytest.raises(ValueError):
        check_webhook_url_syntax(url)


def test_a_refused_url_is_not_retried(monkeypatch):
    from core.services import webhook_notification_service as wns

    slept = []

    async def fake_sleep(delay):
        slept.append(delay)

    monkeypatch.setattr(wns.asyncio, "sleep", fake_sleep)
    job = SimpleNamespace(
        job_id="j1", webhook_url="http://169.254.169.254/latest", id=1, status="completed",
    )
    svc = wns.WebhookNotificationService()
    monkeypatch.setattr(svc, "_build_webhook_payload", lambda j: {"job": j.job_id})
    result = run(svc.send_job_completion_notification(job))
    assert result["status"] == "failed" and result["attempts"] == 1
    assert slept == []  # no retry delay for a target that can never be allowed


def test_dns_failure_is_retryable_but_a_refusal_is_not(monkeypatch):
    from core.services import webhook_notification_service as wns

    def failing(host, port, type=0, **k):
        raise socket.gaierror(socket.EAI_AGAIN, "temporary failure")

    monkeypatch.setattr(ou.socket, "getaddrinfo", failing)
    assert issubclass(ou.WebhookUnresolvable, ValueError)  # schemas/callers still see ValueError
    with pytest.raises(Exception) as exc:
        run(wns.WebhookNotificationService()._send_webhook_request("https://hooks.example.com/x", {}, 1))
    assert not isinstance(exc.value, wns.WebhookURLRejected)  # the retry loop may try again
    assert "lookup failed" in str(exc.value)
