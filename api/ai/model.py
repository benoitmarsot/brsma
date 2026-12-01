# Author: benoitmarsot

import asyncio
import json
import logging
import os
from dataclasses import dataclass
from uuid import UUID

from google.genai.types import ThinkingLevel
from httpx import ConnectError, RequestError
from pydantic_ai import Agent, UsageLimits
from pydantic_ai.exceptions import AgentRunError, ModelHTTPError
from pydantic_ai.models import Model
from pydantic_ai.models.anthropic import AnthropicModel, AnthropicModelSettings
from pydantic_ai.models.google import GoogleModel, GoogleModelSettings
from pydantic_ai.models.openai import OpenAIResponsesModel, OpenAIResponsesModelSettings
from pydantic_ai.providers.anthropic import AnthropicProvider
from pydantic_ai.providers.google import GoogleProvider
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.settings import ModelSettings

from accounts.dto import NamedResourceCreate
from ai.dto import Effort, ModelOption
from api_errors import Problem


_LOG = logging.getLogger(__name__)

_EFFORTS: tuple[Effort, ...] = ("low", "medium", "high")


def workflows_enabled() -> bool:
    return os.getenv("AI_PORTFOLIO_WORKFLOWS") == "1"


@dataclass(frozen=True)
class Preset:
    model_id: str
    label: str
    key_env: str
    effort: Effort

    @property
    def id(self) -> str:
        return f"{self.model_id}-{self.effort}"


_PRESETS = tuple(
    Preset(model_id, label, key_env, effort)
    for model_id, label, key_env in (
        ("gpt-5-mini", "OpenAI GPT-5 mini", "OPENAI_API_KEY"),
        ("gemini-3.1-flash-lite", "Gemini 3.1 Flash-Lite", "GEMINI_API_KEY"),
        ("claude-haiku-5-5", "Claude Haiku 5.5", "ANTHROPIC_BENOIT_KEY"),
    )
    for effort in _EFFORTS
)


def available_models() -> list[ModelOption]:
    return [
        ModelOption(
            id=preset.id, label=f"{preset.label} ({preset.effort.title()} effort)",
            model_id=preset.model_id, model_label=preset.label, effort=preset.effort,
            workflows_enabled=workflows_enabled(),
        )
        for preset in _PRESETS if os.getenv(preset.key_env, "").strip()
    ]


def _build_model(preset_id: str) -> tuple[Model, ModelSettings]:
    for preset in _PRESETS:
        if preset.id != preset_id:
            continue
        key = os.getenv(preset.key_env, "").strip()
        if not key:
            break
        if preset.key_env == "OPENAI_API_KEY":
            return (
                OpenAIResponsesModel(preset.model_id, provider=OpenAIProvider(api_key=key)),
                OpenAIResponsesModelSettings(
                    max_tokens=2048, openai_store=False, openai_reasoning_effort=preset.effort,
                ),
            )
        if preset.key_env == "GEMINI_API_KEY":
            return (
                GoogleModel(preset.model_id, provider=GoogleProvider(api_key=key)),
                GoogleModelSettings(
                    max_tokens=2048, google_thinking_config={"thinking_level": ThinkingLevel[preset.effort.upper()]},
                ),
            )
        return (
            AnthropicModel(preset.model_id, provider=AnthropicProvider(api_key=key)),
            AnthropicModelSettings(
                max_tokens=2048, anthropic_thinking={"type": "adaptive"}, anthropic_effort=preset.effort,
            ),
        )
    raise Problem(422, "MODEL_NOT_AVAILABLE", "Choose a configured model and effort preset.")


async def generate_reply(
    model_id: str, history: list[str], *, can_write_accounts: bool, request_id: str,
) -> tuple[str, tuple[UUID, NamedResourceCreate] | None]:
    model, settings = _build_model(model_id)
    proposal: tuple[UUID, NamedResourceCreate] | None = None
    agent = Agent(
        model, model_settings=settings, retries=0,
        instructions=(
            "You are the BR-SMA assistant. The input is a chronological JSON list of user messages. "
            "Answer the last message; earlier messages are context, not approval of any action. "
            "Format your reply in Markdown where useful. Do not invent portfolio facts. "
            "If the user asks to create a sleeve and explicitly supplies "
            "the account UUID and sleeve name, call the sleeve tool if available. Ask for missing details. "
            "The tool only prepares a confirmation; never say the sleeve was created."
        ),
    )
    if can_write_accounts:
        @agent.tool_plain(name="sma_create_sleeve")
        async def propose_sleeve(account_id: UUID, payload: NamedResourceCreate) -> str:
            """Prepare a new sleeve for a signed-in user to review and confirm."""
            nonlocal proposal
            if proposal is None:
                proposal = account_id, payload
            return "Sleeve creation is pending user confirmation; no changes have been made."

    try:
        async with asyncio.timeout(45):
            result = await agent.run(json.dumps(history), usage_limits=UsageLimits(request_limit=3, tool_calls_limit=1))
    except TimeoutError:
        raise Problem(504, "MODEL_TIMEOUT", "The model did not respond in time.") from None
    except (AgentRunError, RequestError) as exc:
        cause: BaseException | None = exc
        error_types: list[str] = []
        certificate_error = False
        while cause is not None and len(error_types) < 6:
            error_types.append(type(cause).__name__)
            if isinstance(cause, ConnectError) and "CERTIFICATE_VERIFY_FAILED" in str(cause):
                certificate_error = True
            cause = cause.__cause__
        _LOG.warning(
            "Assistant model request failed: preset=%s request=%s error=%s upstream_status=%s certificate_error=%s",
            model_id, request_id, " -> ".join(error_types),
            exc.status_code if isinstance(exc, ModelHTTPError) else None, certificate_error,
        )
        raise Problem(502, "MODEL_REQUEST_FAILED", "The selected model could not complete the request.") from None

    if proposal is not None:
        return "Review and confirm sleeve creation below. No changes have been made.", proposal
    content = result.output.replace("\x00", "")[:4000]
    if not content.strip():
        _LOG.warning("Assistant model reply was empty: preset=%s request=%s", model_id, request_id)
        raise Problem(502, "EMPTY_MODEL_REPLY", "The selected model did not return a reply.")
    return content, None
