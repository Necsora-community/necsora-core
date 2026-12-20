"""The JWKS resolver identifies itself, so CDNs do not block it."""

import contextlib
import json
from unittest import mock

from necsora_core import auth


def test_discovery_and_jwks_send_user_agent():
    seen = {}

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, *a):
            return json.dumps({"jwks_uri": "https://x/jwks"}).encode()

    def fake_urlopen(request, timeout=None):
        seen["ua"] = request.get_header("User-agent")
        return Resp()

    resolver = auth._JwksResolver("https://issuer.example", None)
    with mock.patch.object(auth.urllib.request, "urlopen", fake_urlopen):
        assert resolver._discover() == "https://x/jwks"
    assert seen["ua"] == auth.USER_AGENT

    with mock.patch.object(auth.jwt, "PyJWKClient") as client:
        resolver._jwks_url = "https://x/jwks"
        with contextlib.suppress(Exception):
            resolver("tok")
    assert client.call_args.kwargs["headers"] == {"User-Agent": auth.USER_AGENT}
