"""Shared lock errors for the Hailing launcher and native hook."""


class LockBusyError(ValueError):
    """A state operation already owns the monitor lock."""
