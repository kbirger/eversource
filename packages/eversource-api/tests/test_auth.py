import asyncio
import base64
import hashlib
import re
import traceback

import aiohttp
import pytest
from aioresponses import aioresponses
from yarl import URL

from eversource_api.auth import OktaAuth, OktaConfig
from eversource_api.exceptions import (
    AuthenticationError,
    CredentialsRejectedError,
    MfaRequiredError,
)

AUTHN = "https://eversource-external.okta.com/api/v1/authn"
ISSUER = "https://eversource-external.okta.com/oauth2/ausrjxam6icWYMIj41t7"
AUTHORIZE = re.compile(
    r"https://eversource-external\.okta\.com/oauth2/ausrjxam6icWYMIj41t7/v1/authorize\?.*"
)
TOKEN = f"{ISSUER}/v1/token"
CALLBACK = "https://www.eversource.com/security/account/Login"


def mock_success(m, token="tok-1", expires_in=3600):
    m.post(AUTHN, payload={"status": "SUCCESS", "sessionToken": "st-1"})
    m.get(AUTHORIZE, status=302, headers={"Location": f"{CALLBACK}?code=code-1&state=abc"})
    m.post(TOKEN, payload={"access_token": token, "expires_in": expires_in, "token_type": "Bearer"})


def calls(m, method, path):
    return [
        (url, call)
        for (verb, url), made in m.requests.items()
        if verb == method and url.path.endswith(path)
        for call in made
    ]


@pytest.fixture
def mocked():
    with aioresponses() as m:
        yield m


@pytest.fixture
async def auth():
    async with aiohttp.ClientSession() as session:
        yield OktaAuth(session, "user", "pw")


async def test_access_token_runs_the_three_step_flow(mocked, auth):
    mock_success(mocked)
    assert await auth.access_token() == "tok-1"

    [(_, authn)] = calls(mocked, "POST", "/authn")
    assert authn.kwargs["json"] == {"username": "user", "password": "pw"}

    [(url, authorize)] = calls(mocked, "GET", "/authorize")
    query = URL(url).query
    assert query["client_id"] == "0oarjx5m8i3r1586a1t7"
    assert query["response_type"] == "code"
    assert query["scope"] == "openid email profile"
    assert query["sessionToken"] == "st-1"
    assert query["prompt"] == "none"
    assert query["code_challenge_method"] == "S256"
    assert query["redirect_uri"] == OktaConfig().redirect_uri
    assert authorize.kwargs["allow_redirects"] is False

    [(_, token)] = calls(mocked, "POST", "/token")
    form = token.kwargs["data"]
    assert form["grant_type"] == "authorization_code"
    assert form["code"] == "code-1"
    digest = hashlib.sha256(form["code_verifier"].encode()).digest()
    assert base64.urlsafe_b64encode(digest).rstrip(b"=").decode() == query["code_challenge"]


async def test_token_is_cached_until_near_expiry(mocked, auth):
    mock_success(mocked)
    assert await auth.access_token() == await auth.access_token() == "tok-1"
    assert len(calls(mocked, "POST", "/authn")) == 1


async def test_token_with_less_than_60_seconds_left_is_replaced(mocked, auth):
    mock_success(mocked, expires_in=30)
    mock_success(mocked, token="tok-2")
    assert await auth.access_token() == "tok-1"
    assert await auth.access_token() == "tok-2"


async def test_invalidate_forces_a_new_sign_in(mocked, auth):
    mock_success(mocked)
    mock_success(mocked, token="tok-2")
    assert await auth.access_token() == "tok-1"
    auth.invalidate()
    assert await auth.access_token() == "tok-2"


async def test_concurrent_calls_share_one_sign_in(mocked, auth):
    mock_success(mocked)
    tokens = await asyncio.gather(*(auth.access_token() for _ in range(5)))
    assert tokens == ["tok-1"] * 5
    assert len(calls(mocked, "POST", "/authn")) == 1


async def test_wrong_password_raises_and_does_not_retry(mocked, auth):
    mocked.post(AUTHN, status=401, payload={"errorCode": "E0000004"}, repeat=True)
    with pytest.raises(AuthenticationError):
        await auth.access_token()
    assert len(calls(mocked, "POST", "/authn")) == 1
    assert calls(mocked, "GET", "/authorize") == []


@pytest.mark.parametrize("status", ["MFA_REQUIRED", "MFA_ENROLL"])
async def test_second_factor_status_raises_mfa_required(mocked, auth, status):
    mocked.post(AUTHN, payload={"status": status})
    with pytest.raises(MfaRequiredError):
        await auth.access_token()
    assert calls(mocked, "GET", "/authorize") == []


@pytest.mark.parametrize("status", ["LOCKED_OUT", "PASSWORD_EXPIRED"])
async def test_other_status_raises_authentication_error_with_the_status(mocked, auth, status):
    mocked.post(AUTHN, payload={"status": status})
    with pytest.raises(AuthenticationError, match=status):
        await auth.access_token()


async def test_authorize_without_code_raises_authentication_error(mocked, auth):
    mocked.post(AUTHN, payload={"status": "SUCCESS", "sessionToken": "st-1"})
    location = f"{CALLBACK}?error=login_required&error_description=x"
    mocked.get(AUTHORIZE, status=302, headers={"Location": location})
    with pytest.raises(AuthenticationError, match="login_required"):
        await auth.access_token()


async def test_errors_do_not_contain_the_password(mocked, auth):
    mocked.post(AUTHN, status=401, payload={"errorCode": "E0000004"})
    with pytest.raises(AuthenticationError) as caught:
        await auth.access_token()
    assert "pw" not in str(caught.value)
    assert "pw" not in repr(caught.value)


async def test_request_errors_do_not_leak_the_session_token(mocked, auth):
    mocked.post(AUTHN, payload={"status": "SUCCESS", "sessionToken": "st-secret"})
    error = aiohttp.ConnectionTimeoutError(
        f"Connection timeout to host {ISSUER}/v1/authorize?sessionToken=st-secret"
    )
    mocked.get(AUTHORIZE, exception=error)
    with pytest.raises(AuthenticationError) as caught:
        await auth.access_token()
    assert "st-secret" not in "".join(traceback.format_exception(caught.value))
    assert "ConnectionTimeoutError" in str(caught.value)


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        ({"status": 401, "payload": {"errorCode": "E0000004"}}, AuthenticationError),
        ({"payload": {"status": "LOCKED_OUT"}}, AuthenticationError),
        ({"payload": {"status": "MFA_REQUIRED"}}, MfaRequiredError),
    ],
)
async def test_rejected_credentials_are_never_sent_again(mocked, auth, reply, expected):
    mocked.post(AUTHN, repeat=True, **reply)
    results = await asyncio.gather(
        *(auth.access_token() for _ in range(3)), return_exceptions=True
    )
    auth.invalidate()
    with pytest.raises(expected):
        await auth.access_token()
    assert all(isinstance(r, expected) for r in results)
    assert len(calls(mocked, "POST", "/authn")) == 1


@pytest.mark.parametrize("status", [429, 503])
async def test_temporary_failures_can_be_tried_again(mocked, auth, status):
    mocked.post(AUTHN, status=status)
    mock_success(mocked)
    with pytest.raises(AuthenticationError):
        await auth.access_token()
    assert await auth.access_token() == "tok-1"


async def test_a_401_raises_credentials_rejected_and_the_second_call_sends_nothing(mocked, auth):
    mocked.post(AUTHN, status=401, payload={"errorCode": "E0000004"}, repeat=True)
    for _ in range(2):
        with pytest.raises(CredentialsRejectedError):
            await auth.access_token()
    assert len(calls(mocked, "POST", "/authn")) == 1
    assert isinstance(auth.rejection, CredentialsRejectedError)


async def test_a_locked_out_status_raises_credentials_rejected(mocked, auth):
    mocked.post(AUTHN, payload={"status": "LOCKED_OUT"})
    with pytest.raises(CredentialsRejectedError, match="LOCKED_OUT"):
        await auth.access_token()
    assert isinstance(auth.rejection, CredentialsRejectedError)


async def test_mfa_is_not_a_rejected_password(mocked, auth):
    mocked.post(AUTHN, payload={"status": "MFA_REQUIRED"})
    with pytest.raises(MfaRequiredError) as caught:
        await auth.access_token()
    assert not isinstance(caught.value, CredentialsRejectedError)
    assert isinstance(auth.rejection, MfaRequiredError)
    assert not isinstance(auth.rejection, CredentialsRejectedError)


async def test_there_is_no_rejection_before_or_after_a_good_sign_in(mocked, auth):
    assert auth.rejection is None
    mock_success(mocked)
    await auth.access_token()
    assert auth.rejection is None


@pytest.mark.parametrize(
    "reply",
    [{"status": 503}, {"exception": aiohttp.ClientConnectionError("down")}],
)
async def test_temporary_failures_are_not_a_rejection(mocked, auth, reply):
    mocked.post(AUTHN, **reply)
    with pytest.raises(AuthenticationError) as caught:
        await auth.access_token()
    assert not isinstance(caught.value, CredentialsRejectedError)
    assert auth.rejection is None
