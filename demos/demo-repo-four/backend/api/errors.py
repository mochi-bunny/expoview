"""Errors that become HTTP responses."""


class ApiError(Exception):
    """An error with an HTTP status code."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message
