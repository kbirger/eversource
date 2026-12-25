"""Okta sign-in: password, authorization code with PKCE, access token."""

import asyncio
import base64
import hashlib
import secrets
import time
from dataclasses import dataclass

import aiohttp
from yarl import URL

from .exceptions import AuthenticationError, CredentialsRejectedError, MfaRequiredError

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36"
)

_EXPIRY_MARGIN = 60.0


@dataclass(frozen=True, slots=True)
class OktaConfig:
    host: str = "https://eversource-external.okta.com"
    issuer: str = "https://eversource-external.okta.com/oauth2/ausrjxam6icWYMIj41t7"
    client_id: str = "0oarjx5m8i3r1586a1t7"
    redirect_uri: str = "https://www.eversource.com/security/account/Login"
    scope: str = "openid email profile"


def _challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


class OktaAuth:
    """Get and cache an access token. One failed step is never retried."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        username: str,
        password: str,
        *,
        config: OktaConfig = OktaConfig(),
        user_agent: str = DEFAULT_USER_AGENT,
    ) -> None:
        self._session = session
        self._username = username
        self._password = password
        self._config = config
        self._headers = {"User-Agent": user_agent, "Accept": "application/json"}
        self._lock = asyncio.Lock()
        self._token: str | None = None
        self._expires_at = 0.0
        # Set when Okta rejects the credentials. Repeated attempts lock the account.
        self._rejection: tuple[type[AuthenticationError], str] | None = None

    async def access_token(self) -> str:
        async with self._lock:
            if self._rejection is not None:
                error, message = self._rejection
                raise error(message)
            if self._token is None or time.monotonic() >= self._expires_at - _EXPIRY_MARGIN:
                await self._sign_in()
            return self._token

    @property
    def rejection(self) -> AuthenticationError | None:
        """The stored rejection, or None. Network failures are not stored."""
        if self._rejection is None:
            return None
        error, message = self._rejection
        return error(message)

    def invalidate(self) -> None:
        self._token = None

    async def _sign_in(self) -> None:
        try:
            session_token = await self._session_token()
            verifier = secrets.token_urlsafe(48)
            code = await self._authorization_code(session_token, _challenge(verifier))
            await self._exchange(code, verifier)
        except (aiohttp.ClientError, TimeoutError) as err:
            # No chaining: the aiohttp error can hold a URL with the session token.
            raise AuthenticationError(
                f"sign-in request failed ({type(err).__name__})"
            ) from None

    async def _json(self, response: aiohttp.ClientResponse, step: str) -> dict:
        if response.status != 200:
            raise AuthenticationError(f"{step} failed with status {response.status}")
        try:
            body = await response.json(content_type=None)
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise AuthenticationError(f"{step} returned an unreadable reply")
        return body

    def _reject(
        self, error: type[AuthenticationError], message: str
    ) -> AuthenticationError:
        self._rejection = (error, message)
        return error(message)

    async def _session_token(self) -> str:
        async with self._session.post(
            f"{self._config.host}/api/v1/authn",
            json={"username": self._username, "password": self._password},
            headers=self._headers,
        ) as response:
            if response.status in (401, 403):
                raise self._reject(
                    CredentialsRejectedError,
                    f"sign-in failed with status {response.status}. "
                    "Make sure that the username and password are correct",
                )
            body = await self._json(response, "sign-in")
        status = body.get("status")
        if status in ("MFA_REQUIRED", "MFA_ENROLL"):
            raise self._reject(
                MfaRequiredError,
                f"the account needs a second factor ({status}), which is not supported",
            )
        if status != "SUCCESS" or not body.get("sessionToken"):
            raise self._reject(
                CredentialsRejectedError, f"sign-in was not successful: status {status}"
            )
        return body["sessionToken"]

    async def _authorization_code(self, session_token: str, challenge: str) -> str:
        params = {
            "client_id": self._config.client_id,
            "response_type": "code",
            "scope": self._config.scope,
            "redirect_uri": self._config.redirect_uri,
            "state": secrets.token_urlsafe(16),
            "nonce": secrets.token_urlsafe(16),
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "sessionToken": session_token,
            "prompt": "none",
        }
        async with self._session.get(
            f"{self._config.issuer}/v1/authorize",
            params=params,
            headers=self._headers,
            allow_redirects=False,
        ) as response:
            query = URL(response.headers.get("Location", "")).query
            if code := query.get("code"):
                return code
            reason = query.get("error", f"status {response.status}")
            raise AuthenticationError(f"authorization failed: {reason}")

    async def _exchange(self, code: str, verifier: str) -> None:
        async with self._session.post(
            f"{self._config.issuer}/v1/token",
            data={
                "grant_type": "authorization_code",
                "client_id": self._config.client_id,
                "redirect_uri": self._config.redirect_uri,
                "code": code,
                "code_verifier": verifier,
            },
            headers=self._headers,
        ) as response:
            body = await self._json(response, "token request")
        try:
            token, lifetime = str(body["access_token"]), float(body["expires_in"])
        except (KeyError, TypeError, ValueError):
            raise AuthenticationError("token request returned an unreadable reply") from None
        self._token, self._expires_at = token, time.monotonic() + lifetime
