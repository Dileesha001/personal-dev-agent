"""Explicit scoped AWS reads. Importing this package performs no AWS calls."""
from .reads import AwsReadConnector, AwsReadError, ReadScope

__all__ = ["AwsReadConnector", "AwsReadError", "ReadScope"]
