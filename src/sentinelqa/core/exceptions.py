"""Domain exceptions used to report expected application failures."""


class SentinelQAError(Exception):
    """Base class for application-level errors."""


class ProviderConfigurationError(SentinelQAError):
    """Raised when a live provider cannot be configured safely."""


class NotFoundError(SentinelQAError):
    """Raised when a requested record does not exist."""


class ConflictError(SentinelQAError):
    """Raised when a write would violate an invariant of stored data."""


class IntegrityError(SentinelQAError):
    """Raised when stored content no longer matches its recorded hash."""


class PromptRenderError(SentinelQAError):
    """Raised when a prompt template cannot be rendered from the given inputs."""


class LoadError(SentinelQAError):
    """Raised when a dataset, prompt or suite file is missing or invalid."""


class EvaluatorError(SentinelQAError):
    """Raised for invalid evaluator configuration or unusable case data.

    Messages must never contain model output.
    """
