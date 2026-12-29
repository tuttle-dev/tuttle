"""The language model the user has set up: its settings, the models it offers, and how to ask it."""

from typing import List

import httpx
from loguru import logger
from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
class LLMConfig(BaseModel):
    """LLM provider configuration.

    provider is either "ollama" (local, with model discovery) or "openai"
    (any OpenAI-API-compatible endpoint: OpenAI, Anthropic, Together, Groq,
    vLLM, etc.).
    """

    provider: str = Field(default="ollama", description="LLM provider: ollama or openai")
    base_url: str = Field(
        default="http://localhost:11434",
        description="Base URL (Ollama server or OpenAI-compatible endpoint)",
    )
    model: str = Field(default="", description="Selected model name")
    api_key: str = Field(default="", description="API key (required for OpenAI-compatible providers)")
    request_timeout: float = Field(default=600.0, description="LLM request timeout in seconds")


def load_config() -> LLMConfig:
    """Load LLM config from the centralized app.db."""
    from tuttle.storage.app_db import AppDatabase

    db = AppDatabase()
    data = db.get_llm_config()
    # Migrate legacy provider names to the unified "openai" provider.
    if data.get("provider") not in ("ollama", "openai"):
        data["provider"] = "openai"
    return LLMConfig(**data)


def save_config(config: LLMConfig) -> LLMConfig:
    """Persist LLM config to the centralized app.db."""
    from tuttle.storage.app_db import AppDatabase

    db = AppDatabase()
    db.save_llm_config(config.model_dump())
    return config


# ---------------------------------------------------------------------------
# Model discovery
# ---------------------------------------------------------------------------
class ModelListError(RuntimeError):
    """The provider's models could not be listed; the message says what to do."""


def _model_list_error(e: Exception, base_url: str, provider: str) -> ModelListError:
    if isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout)):
        if provider == "ollama":
            return ModelListError(f"Ollama isn't running at {base_url}. Start Ollama, or choose another provider.")
        return ModelListError(f"Nothing answers at {base_url}. Check the URL and your internet connection.")
    if isinstance(e, httpx.HTTPStatusError):
        status = e.response.status_code
        if status in (401, 403):
            return ModelListError("The provider refused the API key. Check the key.")
        if status == 404 and provider != "ollama":
            return ModelListError(f"{base_url} has no list of models. Check the URL: it usually ends in /v1.")
        return ModelListError(f"{base_url} answered with error {status}. Check the URL.")
    return ModelListError(f"The models at {base_url} could not be listed ({e}). Check the URL.")


def get_available_models(base_url: str, provider: str = "ollama", api_key: str = "") -> List[str]:
    """Fetch available model names from the configured provider.

    For Ollama uses ``/api/tags``; for OpenAI-compatible endpoints uses
    ``/v1/models`` (or ``/models`` if *base_url* already ends with ``/v1``).
    Raises ModelListError with a message for the user.
    """
    stripped = base_url.rstrip("/")
    if provider == "ollama":
        url, headers, key = f"{stripped}/api/tags", {}, "name"
    else:
        url = f"{stripped}/models" if stripped.endswith("/v1") else f"{stripped}/v1/models"
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        key = "id"
    try:
        resp = httpx.get(url, headers=headers, timeout=10.0)
        resp.raise_for_status()
        data = resp.json()
    except Exception as e:
        logger.warning(f"Failed to fetch models from {url}: {e}")
        raise _model_list_error(e, base_url, provider) from e
    models = data.get("models" if provider == "ollama" else "data", [])
    return [m[key] for m in models if key in m]


# ---------------------------------------------------------------------------
# LLM instantiation
# ---------------------------------------------------------------------------
def get_llm(config: LLMConfig):
    """Instantiate a llama_index LLM from config."""
    if config.provider == "ollama":
        from llama_index.llms.ollama import Ollama

        return Ollama(
            model=config.model,
            base_url=config.base_url,
            request_timeout=config.request_timeout,
            thinking=True,
        )

    from llama_index.llms.openai_like import OpenAILike

    return OpenAILike(
        model=config.model,
        api_base=config.base_url,
        api_key=config.api_key or "no-key",
        timeout=config.request_timeout,
        is_chat_model=True,
    )


def structured_complete(sllm, prompt: str, config: LLMConfig):
    """Call sllm.complete with provider-appropriate kwargs.

    OpenAI-compatible providers may reject tool_choice='required'
    (e.g. Anthropic when thinking is enabled). Passing tool_choice='none'
    forces prompt-based JSON extraction instead.
    See https://github.com/run-llama/llama_index/issues/20790
    """
    kwargs = {}
    if config.provider != "ollama":
        kwargs["tool_choice"] = "none"
    return sllm.complete(prompt, **kwargs)
