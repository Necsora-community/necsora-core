"""TokenSource against a small fake catalog on a local port."""

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

import pytest

from necsora_core import TokenRequestError, TokenSource
from necsora_core.auth import USER_AGENT


class FakeCatalog:
    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.lifetime = 3600
        self.delay = 0.0
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"])).decode()
                form = {k: v[0] for k, v in parse_qs(body).items()}
                form["_ua"] = self.headers["User-Agent"]
                form["_path"] = self.path
                outer.requests.append(form)
                if outer.delay:
                    threading.Event().wait(outer.delay)
                if form["subject_token"] != "ncat_good":
                    return self.reply(401, {"error": "invalid_grant", "error_description": "no"})
                if form["audience"] == "off":
                    return self.reply(
                        403, {"error": "invalid_target", "error_description": "not turned on"}
                    )
                if form["audience"] == "broken":
                    return self.reply(200, {"nothing": "useful"})
                n = len(outer.requests)
                self.reply(
                    200,
                    {
                        "access_token": f"tok-{n}",
                        "token_type": "Bearer",
                        "expires_in": outer.lifetime,
                    },
                )

            def reply(self, status, payload):
                data = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def catalog():
    fake = FakeCatalog()
    yield fake
    fake.close()


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_the_token_is_requested_once_and_reused(catalog):
    tokens = TokenSource(catalog.url, "ncat_good")
    assert tokens.token_for("necsora-identity") == "tok-1"
    assert tokens.token_for("necsora-identity") == "tok-1"
    assert len(catalog.requests) == 1
    sent = catalog.requests[0]
    assert sent["grant_type"] == "urn:ietf:params:oauth:grant-type:token-exchange"
    assert sent["subject_token"] == "ncat_good" and sent["audience"] == "necsora-identity"
    assert sent["_path"] == "/oauth/token" and sent["_ua"] == USER_AGENT
    assert "scope" not in sent


def test_each_component_and_scope_has_its_own_token(catalog):
    tokens = TokenSource(catalog.url, "ncat_good")
    a = tokens.token_for("one")
    b = tokens.token_for("two")
    c = tokens.token_for("one", scope="one:read")
    assert len({a, b, c}) == 3
    assert catalog.requests[2]["scope"] == "one:read"


def test_it_renews_shortly_before_the_token_expires(catalog):
    clock = Clock()
    tokens = TokenSource(catalog.url, "ncat_good", refresh_margin=60, clock=clock)
    first = tokens.token_for("m")
    clock.now += 3600 - 61  # one minute and a second to go: still fine
    assert tokens.token_for("m") == first
    clock.now += 2  # inside the margin: renew before it can expire mid-call
    assert tokens.token_for("m") != first
    assert len(catalog.requests) == 2


def test_the_lifetime_comes_from_the_catalog(catalog):
    catalog.lifetime = 120
    clock = Clock()
    tokens = TokenSource(catalog.url, "ncat_good", refresh_margin=60, clock=clock)
    first = tokens.token_for("m")
    clock.now += 61
    assert tokens.token_for("m") != first


def test_headers_for_gives_a_bearer_header(catalog):
    tokens = TokenSource(catalog.url, "ncat_good")
    assert tokens.headers_for("m") == {"Authorization": "Bearer tok-1"}


def test_invalidate_forgets_one_component_or_all(catalog):
    tokens = TokenSource(catalog.url, "ncat_good")
    tokens.token_for("one")
    tokens.token_for("two")
    tokens.invalidate("one")
    assert tokens.token_for("two") == "tok-2"  # untouched
    assert tokens.token_for("one") == "tok-3"
    tokens.invalidate()
    assert tokens.token_for("two") == "tok-4"


def test_refusals_carry_the_oauth_error_and_are_not_cached(catalog):
    tokens = TokenSource(catalog.url, "ncat_good")
    for _ in range(2):
        with pytest.raises(TokenRequestError) as refused:
            tokens.token_for("off")
        assert (refused.value.error, refused.value.status) == ("invalid_target", 403)
    assert len(catalog.requests) == 2  # asked again each time: a refusal is not remembered
    with pytest.raises(TokenRequestError) as revoked:
        TokenSource(catalog.url, "ncat_bad").token_for("m")
    assert revoked.value.error == "invalid_grant" and revoked.value.status == 401


def test_an_unexpected_answer_and_an_unreachable_catalog_are_errors(catalog):
    with pytest.raises(TokenRequestError) as odd:
        TokenSource(catalog.url, "ncat_good").token_for("broken")
    assert odd.value.error == "server_error"
    catalog.close()
    with pytest.raises(TokenRequestError) as down:
        TokenSource(catalog.url, "ncat_good", timeout=1).token_for("m")
    assert down.value.error == "temporarily_unavailable"


def test_concurrent_callers_share_one_request(catalog):
    catalog.delay = 0.3
    tokens = TokenSource(catalog.url, "ncat_good")
    results: list[str] = []
    threads = [
        threading.Thread(target=lambda: results.append(tokens.token_for("m"))) for _ in range(8)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(catalog.requests) == 1 and set(results) == {"tok-1"}


def test_async_callers_work_and_share_the_cache(catalog):
    tokens = TokenSource(catalog.url, "ncat_good")

    async def run():
        return await asyncio.gather(*(tokens.atoken_for("m") for _ in range(5)))

    assert set(asyncio.run(run())) == {"tok-1"}
    assert len(catalog.requests) == 1


def test_the_secret_is_never_shown_and_bad_arguments_are_refused():
    tokens = TokenSource("https://catalog.example.test/", "ncat_secret")
    assert "ncat_secret" not in repr(tokens)
    assert tokens._endpoint == "https://catalog.example.test/oauth/token"
    with pytest.raises(ValueError):
        TokenSource("file:///etc/passwd", "ncat_x")
    with pytest.raises(ValueError):
        TokenSource("https://catalog.example.test", "")
