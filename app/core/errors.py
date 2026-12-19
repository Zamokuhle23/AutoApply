from __future__ import annotations


class AppError(Exception):
    """Base error carrying an HTTP status and a safe user-facing message."""

    status_code = 400
    code = "app_error"

    def __init__(self, message: str, *, code: str | None = None):
        super().__init__(message)
        self.message = message
        if code:
            self.code = code


class NotFoundError(AppError):
    status_code = 404
    code = "not_found"


class ValidationFailure(AppError):
    status_code = 422
    code = "validation_failed"


class ProviderError(AppError):
    status_code = 502
    code = "provider_error"


class ProviderAuthError(ProviderError):
    status_code = 401
    code = "provider_auth"


class ProviderRateLimitError(ProviderError):
    status_code = 429
    code = "provider_rate_limit"

    def __init__(self, message: str, retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after


class ProviderTimeoutError(ProviderError):
    status_code = 504
    code = "provider_timeout"


class ProviderModelNotFoundError(ProviderError):
    status_code = 404
    code = "model_not_found"


class ProviderContextLengthError(ProviderError):
    status_code = 413
    code = "context_length_exceeded"


class ProviderUnavailableError(ProviderError):
    status_code = 503
    code = "provider_unavailable"


class EmptyResponseError(ProviderError):
    code = "empty_response"


class InvalidStructuredOutput(ProviderError):
    code = "invalid_structured_output"


class NoProviderConfigured(ProviderError):
    code = "no_provider"


class LocalOnlyViolation(ProviderError):
    status_code = 403
    code = "local_only_violation"


class UnsafeOperation(AppError):
    status_code = 409
    code = "unsafe_operation"
