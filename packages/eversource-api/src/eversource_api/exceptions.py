"""Exceptions that the package raises on purpose."""


class EversourceError(Exception):
    """Base class for all package errors."""


class AuthenticationError(EversourceError):
    """Sign-in failed."""


class CredentialsRejectedError(AuthenticationError):
    """Okta rejected the username, the password, or the account status."""


class MfaRequiredError(AuthenticationError):
    """The account needs a second factor, which is not supported."""


class ApiError(EversourceError):
    """A request failed. A status of 0 means that no reply arrived."""

    def __init__(self, status: int, path: str) -> None:
        super().__init__(status, path)
        self.status = status
        self.path = path

    def __str__(self) -> str:
        return f"request to {self.path} failed with status {self.status}"


class ParseError(EversourceError):
    """A reply or page did not have the expected structure."""


class ConfigurationError(EversourceError):
    """A value that the caller supplies is missing or wrong."""
