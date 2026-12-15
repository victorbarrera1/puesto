"""Model providers and script handlers.

Every provider takes the rendered system prompt and user prompt and returns
the text plus token counts. HTTP is done with the standard library so
puesto has no dependencies.
"""

from __future__ import annotations

import hashlib
import http.client
import importlib
import importlib.util
import json
import os
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable

from .config import Config, Endpoint, ModelConfig


class ProviderError(Exception):
    """The model or script failed. The message is safe to show customers."""


@dataclass
class Completion:
    text: Any
    tokens_in: int = 0
    tokens_out: int = 0


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4) if text else 0


def _post_json(url: str, body: dict, headers: dict, timeout: float) -> dict:
    data = json.dumps(body).encode("utf-8")
    request = urllib.request.Request(url, data=data, method="POST",
                                     headers={"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        raise ProviderError(f"the model provider answered HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise ProviderError(f"could not reach the model provider ({exc.reason})") from exc
    except TimeoutError as exc:
        raise ProviderError("the model provider took too long to answer") from exc
    except (OSError, http.client.HTTPException) as exc:
        raise ProviderError("the connection to the model provider was lost") from exc
    except json.JSONDecodeError as exc:
        raise ProviderError("the model provider sent a reply that is not JSON") from exc


def _api_key(model: ModelConfig, default_env: str) -> str:
    env = model.api_key_env or default_env
    key = os.environ.get(env, "")
    if not key:
        raise ProviderError(f"the environment variable {env} is not set on the server")
    return key


class MockProvider:
    """Free, offline and deterministic. Good for demos, tests and pricing."""

    def complete(self, endpoint: Endpoint, system: str, prompt: str, inputs: dict) -> Completion:
        digest = hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:6]
        if endpoint.output == "json":
            text = json.dumps({"mock": True, "endpoint": endpoint.name, "inputs": inputs, "id": digest})
        else:
            shown = ", ".join(f"{k}={v!r}" for k, v in inputs.items())
            text = f"[mock {digest}] {endpoint.name} got {shown}. Pick a real [model] provider for real answers."
        return Completion(text, estimate_tokens(system + prompt), estimate_tokens(text))


class OpenAIProvider:
    """OpenAI or any OpenAI-compatible server (Groq, OpenRouter, LM Studio, vLLM...)."""

    default_url = "https://api.openai.com/v1"
    needs_key = True

    def __init__(self, model: ModelConfig):
        self.model = model

    def complete(self, endpoint: Endpoint, system: str, prompt: str, inputs: dict) -> Completion:
        headers = {}
        if self.needs_key or self.model.api_key_env:
            headers["Authorization"] = "Bearer " + _api_key(self.model, "OPENAI_API_KEY")
        messages = ([{"role": "system", "content": system}] if system else []) + [
            {"role": "user", "content": prompt}
        ]
        body = {
            "model": self.model.name,
            "messages": messages,
            "temperature": self.model.temperature,
            "max_tokens": self.model.max_output_tokens,
        }
        if endpoint.output == "json":
            body["response_format"] = {"type": "json_object"}
        url = (self.model.base_url or self.default_url).rstrip("/") + "/chat/completions"
        data = _post_json(url, body, headers, self.model.timeout_seconds)
        try:
            text = data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError("the model provider sent a reply without text") from exc
        usage = data.get("usage") or {}
        return Completion(
            text,
            int(usage.get("prompt_tokens") or estimate_tokens(system + prompt)),
            int(usage.get("completion_tokens") or estimate_tokens(text)),
        )


class OllamaProvider(OpenAIProvider):
    """A local model through Ollama's OpenAI-compatible API. No key, no cost."""

    default_url = "http://localhost:11434/v1"
    needs_key = False


class AnthropicProvider:
    url = "https://api.anthropic.com/v1/messages"

    def __init__(self, model: ModelConfig):
        self.model = model

    def complete(self, endpoint: Endpoint, system: str, prompt: str, inputs: dict) -> Completion:
        headers = {
            "x-api-key": _api_key(self.model, "ANTHROPIC_API_KEY"),
            "anthropic-version": "2023-06-01",
        }
        body = {
            "model": self.model.name,
            "max_tokens": self.model.max_output_tokens,
            "temperature": self.model.temperature,
            "messages": [{"role": "user", "content": prompt}],
        }
        if system:
            body["system"] = system
        url = self.model.base_url.rstrip("/") + "/v1/messages" if self.model.base_url else self.url
        data = _post_json(url, body, headers, self.model.timeout_seconds)
        parts = [b.get("text", "") for b in data.get("content", []) if isinstance(b, dict) and b.get("type") == "text"]
        if not parts:
            raise ProviderError("the model provider sent a reply without text")
        text = "".join(parts)
        usage = data.get("usage") or {}
        return Completion(
            text,
            int(usage.get("input_tokens") or estimate_tokens(system + prompt)),
            int(usage.get("output_tokens") or estimate_tokens(text)),
        )


def make_provider(model: ModelConfig):
    if model.provider == "openai":
        return OpenAIProvider(model)
    if model.provider == "ollama":
        return OllamaProvider(model)
    if model.provider == "anthropic":
        return AnthropicProvider(model)
    return MockProvider()


def load_handler(config: Config, spec: str) -> Callable[..., Any]:
    """Load ``file.py:function`` (relative to the config) or ``package.module:function``."""
    target, _, func_name = spec.rpartition(":")
    if target.endswith(".py"):
        file = (config.base_dir / target).resolve()
        if not file.is_file():
            raise ProviderError(f"script {target} not found next to {config.path.name}")
        module_name = "puesto_handler_" + hashlib.sha256(str(file).encode()).hexdigest()[:10]
        module = sys.modules.get(module_name)
        if module is None:
            loader_spec = importlib.util.spec_from_file_location(module_name, file)
            module = importlib.util.module_from_spec(loader_spec)
            sys.modules[module_name] = module
            try:
                loader_spec.loader.exec_module(module)
            except Exception as exc:  # noqa: BLE001 - the seller's script can raise anything
                del sys.modules[module_name]
                raise ProviderError(f"the script {target} could not be loaded: {type(exc).__name__}") from exc
    else:
        try:
            module = importlib.import_module(target)
        except Exception as exc:  # noqa: BLE001
            raise ProviderError(f"the script {target} could not be loaded: {type(exc).__name__}") from exc
    func = getattr(module, func_name, None)
    if not callable(func):
        raise ProviderError(f"{spec}: no function named {func_name!r}")
    return func


def run_handler(config: Config, endpoint: Endpoint, inputs: dict) -> Completion:
    func = load_handler(config, endpoint.handler)
    try:
        result = func(**inputs)
    except ProviderError:
        raise
    except Exception as exc:  # noqa: BLE001 - the seller's script can raise anything
        raise ProviderError(f"the script failed: {type(exc).__name__}") from exc
    if isinstance(result, Completion):
        return result
    return Completion(result, 0, 0)
