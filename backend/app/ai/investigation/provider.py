"""Configured OpenAI-compatible model adapter and provider protocol."""

import asyncio
import logging
import time
from typing import Any, Protocol

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from pydantic import ValidationError

from app.ai.investigation.errors import (
    InvestigationError,
    ProviderAuthenticationError,
    ProviderCallError,
    ProviderInvalidRequestError,
    ProviderRateLimitError,
    ProviderRemoteError,
    ProviderResponseError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from app.ai.investigation.prompts import system_prompt, user_message
from app.ai.investigation.schemas import ModelInvestigationDraft, ProviderResponse
from app.config import Settings, get_settings
from app.evaluation.taxonomy import DEFAULT_ROOT_CAUSE_TAXONOMY
from app.observability.metrics import metrics
from app.rag.schemas import RetrievedKnowledge
from app.schemas.investigation_model_input import InvestigationModelInput
from app.security.redaction import redact_json

logger = logging.getLogger("datasentinel.ai.investigation.provider")


class InvestigationProvider(Protocol):
    async def investigate(
        self,
        context: InvestigationModelInput,
        *,
        correction_errors: list[str] | None = None,
        prior_draft: dict[str, Any] | None = None,
        retrieved_knowledge: list[RetrievedKnowledge] | None = None,
    ) -> ProviderResponse: ...


def _exception_category(exc: Exception) -> str:
    name = type(exc).__name__.casefold()
    status = getattr(exc, "status_code", None)
    if "auth" in name or status == 401:
        return "authentication"
    if "timeout" in name or isinstance(exc, TimeoutError):
        return "timeout"
    if "ratelimit" in name or status == 429:
        return "rate_limit"
    if "badrequest" in name or "invalidrequest" in name or status in {400, 404, 422}:
        return "invalid_request"
    if isinstance(status, int) and status >= 500:
        return "remote"
    if any(part in name for part in ("connection", "internalserver", "serviceunavailable")):
        return "remote"
    return "provider_error"


class OpenAICompatibleInvestigationProvider:
    """LangChain ChatOpenAI adapter using the repository's existing OpenAI settings."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        if not self._settings.openai_api_key.strip():
            raise ProviderUnavailableError()
        self._model_name = self._settings.openai_model
        self._model = ChatOpenAI(
            model=self._settings.openai_model,
            api_key=self._settings.openai_api_key,
            base_url=self._settings.openai_base_url,
            temperature=self._settings.openai_temperature,
            timeout=self._settings.openai_timeout_seconds,
            max_retries=0,
        ).with_structured_output(ModelInvestigationDraft, include_raw=True)

    async def investigate(
        self,
        context: InvestigationModelInput,
        *,
        correction_errors: list[str] | None = None,
        prior_draft: dict[str, Any] | None = None,
        retrieved_knowledge: list[RetrievedKnowledge] | None = None,
    ) -> ProviderResponse:
        context_json = context.model_dump_json()
        safe_prior = redact_json(prior_draft) if prior_draft is not None else None
        prior_json = None
        if safe_prior is not None:
            import json

            prior_json = json.dumps(safe_prior, sort_keys=True, separators=(",", ":"))
        messages = [
            SystemMessage(content=system_prompt(DEFAULT_ROOT_CAUSE_TAXONOMY)),
            HumanMessage(
                content=user_message(
                    context_json,
                    retrieved_knowledge_json=(
                        json.dumps(
                            [item.model_dump(mode="json") for item in retrieved_knowledge],
                            sort_keys=True,
                            separators=(",", ":"),
                        )
                        if retrieved_knowledge
                        else None
                    ),
                    correction_errors=correction_errors,
                    prior_draft_json=prior_json,
                )
            ),
        ]
        max_retries = self._settings.openai_max_retries
        for attempt in range(max_retries + 1):
            started = time.monotonic()
            try:
                response = await self._model.ainvoke(messages)
                elapsed_ms = max(0.0, (time.monotonic() - started) * 1_000)
                metrics.incr("datasentinel_ai_provider_request_duration_ms_total", elapsed_ms)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                elapsed_ms = max(0.0, (time.monotonic() - started) * 1_000)
                metrics.incr("datasentinel_ai_provider_request_duration_ms_total", elapsed_ms)
                category = _exception_category(exc)
                metrics.incr("datasentinel_ai_provider_requests_total", outcome=category)
                transient = category in {"timeout", "rate_limit", "remote"}
                if transient and attempt < max_retries:
                    metrics.incr("datasentinel_ai_provider_retries_total")
                    delay = self._settings.openai_retry_backoff_seconds * (2**attempt)
                    logger.warning(
                        "AI provider request will retry",
                        extra={"event": "ai.provider.retry", "category": category},
                    )
                    await asyncio.sleep(delay)
                    continue
                if category == "authentication":
                    raise ProviderAuthenticationError() from exc
                if category == "timeout":
                    raise ProviderTimeoutError() from exc
                if category == "rate_limit":
                    raise ProviderRateLimitError() from exc
                if category == "remote":
                    raise ProviderRemoteError() from exc
                if category == "invalid_request":
                    raise ProviderInvalidRequestError() from exc
                raise ProviderCallError() from exc

            if not isinstance(response, dict) or response.get("parsing_error") is not None:
                metrics.incr("datasentinel_ai_invalid_structured_responses_total")
                raise ProviderResponseError()
            parsed = response.get("parsed")
            try:
                draft = (
                    parsed
                    if isinstance(parsed, ModelInvestigationDraft)
                    else ModelInvestigationDraft.model_validate(parsed)
                )
            except (ValidationError, TypeError, ValueError) as exc:
                metrics.incr("datasentinel_ai_invalid_structured_responses_total")
                raise ProviderResponseError() from exc

            raw = response.get("raw")
            usage = getattr(raw, "usage_metadata", None) or {}
            response_metadata = getattr(raw, "response_metadata", None) or {}
            reported_model = response_metadata.get("model_name") or response_metadata.get("model")
            model_version = reported_model if isinstance(reported_model, str) else None
            input_tokens = usage.get("input_tokens") if isinstance(usage, dict) else None
            output_tokens = usage.get("output_tokens") if isinstance(usage, dict) else None
            if not isinstance(input_tokens, int) or input_tokens < 0:
                input_tokens = None
            if not isinstance(output_tokens, int) or output_tokens < 0:
                output_tokens = None
            metrics.incr("datasentinel_ai_provider_requests_total", outcome="success")
            if input_tokens is not None:
                metrics.incr("datasentinel_ai_input_tokens_total", float(input_tokens))
            if output_tokens is not None:
                metrics.incr("datasentinel_ai_output_tokens_total", float(output_tokens))
            return ProviderResponse(
                draft=draft,
                model_name=self._model_name,
                model_version=model_version,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                retries=attempt,
                request_latency_ms=elapsed_ms,
            )

        raise ProviderCallError()


def configured_provider(settings: Settings | None = None) -> InvestigationProvider:
    try:
        return OpenAICompatibleInvestigationProvider(settings)
    except InvestigationError:
        raise
    except Exception as exc:
        logger.warning(
            "AI provider configuration could not be initialized",
            extra={"event": "ai.provider.configuration_failed"},
        )
        raise ProviderCallError() from exc
