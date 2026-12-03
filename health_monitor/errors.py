"""Exceptions that map onto the exit codes."""


class MonitorError(Exception):
    pass


class ConfigError(MonitorError):
    """Bad or missing configuration. Exits 2."""


class StorageError(MonitorError):
    """Database failure. Exits 2."""
