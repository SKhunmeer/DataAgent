"""Safe typed errors emitted by the investigation provider and workflow."""

from typing import Literal

InvestigationErrorCategory = Literal[
    "provider_unavailable",
    "provider_authentication",
    "provider_rate_limited",
    "provider_timeout",
    "provider_unavailable_remote",
    "provider_invalid_request",
    "provider_error",
    "invalid_model_output",
    "invalid_context",
    "internal_error",
]


class InvestigationError(Exception):
    def __init__(self, category: InvestigationErrorCategory) -> None:
        super().__init__(category)
        self.category = category


class ProviderUnavailableError(InvestigationError):
    def __init__(self) -> None:
        super().__init__("provider_unavailable")


class ProviderAuthenticationError(InvestigationError):
    def __init__(self) -> None:
        super().__init__("provider_authentication")


class ProviderRateLimitError(InvestigationError):
    def __init__(self) -> None:
        super().__init__("provider_rate_limited")


class ProviderTimeoutError(InvestigationError):
    def __init__(self) -> None:
        super().__init__("provider_timeout")


class ProviderRemoteError(InvestigationError):
    def __init__(self) -> None:
        super().__init__("provider_unavailable_remote")


class ProviderInvalidRequestError(InvestigationError):
    def __init__(self) -> None:
        super().__init__("provider_invalid_request")


class ProviderResponseError(InvestigationError):
    def __init__(self) -> None:
        super().__init__("invalid_model_output")


class ProviderCallError(InvestigationError):
    def __init__(self) -> None:
        super().__init__("provider_error")
