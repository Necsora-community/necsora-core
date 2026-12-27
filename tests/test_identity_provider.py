"""When the identity provider does not answer, tokens cannot be checked: say so, with 503."""

import pytest

from necsora_core.auth import TokenVerifier, _JwksResolver
from necsora_core.errors import ServiceUnavailable
from necsora_core.testing import LocalIssuer

NOBODY = "http://127.0.0.1:1"  # nothing listens here


@pytest.mark.parametrize("jwks_url", [None, f"{NOBODY}/jwks.json"], ids=["discovery", "keys"])
def test_unreachable_identity_provider(jwks_url):
    issuer = LocalIssuer(issuer=NOBODY)
    verifier = TokenVerifier(
        issuer=NOBODY, audience="test", key_resolver=_JwksResolver(NOBODY, jwks_url)
    )
    # LocalIssuer signs without a key id, which the JWKS lookup needs to fetch the keys
    token = issuer.token()
    with pytest.raises(ServiceUnavailable) as raised:
        verifier.verify(token)
    assert raised.value.status == 503
