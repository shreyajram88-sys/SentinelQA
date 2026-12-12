"""Domain exceptions used to report expected application failures."""


class SentinelQAError(Exception):
    """Base class for application-level errors."""


class ProviderConfigurationError(SentinelQAError):
    """Raised when a live provider cannot be configured safely."""
