"""Errors raised by this library."""


class KushSmartError(Exception):
    """Base class of every error raised here."""


class KushSmartConnectionError(KushSmartError):
    """The service could not be reached."""


class InvalidCredentials(KushSmartError):
    """The service refused the credentials."""
