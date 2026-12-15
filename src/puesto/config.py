"""Load and validate ``puesto.toml``."""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PROVIDERS = ("mock", "openai", "ollama", "anthropic")
INPUT_TYPES = ("string", "integer", "number", "boolean")
NAME_RE = re.compile(r"^[a-z][a-z0-9_-]{0,47}$")
PLACEHOLDER_RE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")


class ConfigError(Exception):
    """The config file is missing or has a problem the user must fix."""


@dataclass
class InputSpec:
    name: str
    type: str = "string"
    required: bool = False
    default: Any = None
    description: str = ""
    enum: list[Any] | None = None
    max_length: int | None = None
    minimum: float | None = None
    maximum: float | None = None


@dataclass
class Endpoint:
    name: str
    description: str = ""
    system: str = ""
    template: str = ""
    handler: str = ""
    output: str = "text"
    inputs: dict[str, InputSpec] = field(default_factory=dict)

    @property
    def kind(self) -> str:
        return "script" if self.handler else "prompt"


@dataclass
class Plan:
    name: str
    monthly_requests: int
    per_minute: int = 0
    price: str = ""
    description: str = ""


@dataclass
class ModelConfig:
    provider: str = "mock"
    name: str = ""
    api_key_env: str = ""
    base_url: str = ""
    temperature: float = 0.7
    max_output_tokens: int = 512
    timeout_seconds: float = 60.0


@dataclass
class Config:
    path: Path
    name: str
    description: str = ""
    public_url: str = ""
    protect_prompt: bool = True
    model: ModelConfig = field(default_factory=ModelConfig)
    endpoints: dict[str, Endpoint] = field(default_factory=dict)
    plans: dict[str, Plan] = field(default_factory=dict)
    monthly_token_budget: int = 0
    max_input_chars: int = 8000
    db: str = "puesto.db"

    @property
    def base_dir(self) -> Path:
        return self.path.parent

    def db_path(self) -> Path:
        db = Path(self.db)
        return db if db.is_absolute() else self.base_dir / db


def _read_text(base: Path, value: str, what: str) -> str:
    file = base / value
    try:
        return file.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"{what}: cannot read {value!r} ({exc.strerror}).") from exc


def _section(data: dict, key: str) -> dict:
    value = data.get(key, {})
    if not isinstance(value, dict):
        raise ConfigError(f"[{key}] must be a table.")
    return value


def _input(endpoint: str, name: str, raw: Any) -> InputSpec:
    where = f"endpoint {endpoint!r}, input {name!r}"
    if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", name):
        raise ConfigError(f"{where}: names may only use letters, digits and _.")
    if not isinstance(raw, dict):
        raise ConfigError(f"{where}: must be a table like {{ type = \"string\" }}.")
    spec = InputSpec(
        name=name,
        type=raw.get("type", "string"),
        required=bool(raw.get("required", False)),
        default=raw.get("default"),
        description=str(raw.get("description", "")),
        enum=raw.get("enum"),
        max_length=raw.get("max_length"),
        minimum=raw.get("min"),
        maximum=raw.get("max"),
    )
    if spec.type not in INPUT_TYPES:
        raise ConfigError(f"{where}: type must be one of {', '.join(INPUT_TYPES)}.")
    if spec.enum is not None and not (isinstance(spec.enum, list) and spec.enum):
        raise ConfigError(f"{where}: enum must be a non-empty list.")
    if spec.required and spec.default is not None:
        raise ConfigError(f"{where}: an input with a default cannot be required.")
    return spec


def _endpoint(base: Path, raw: Any, index: int) -> Endpoint:
    if not isinstance(raw, dict):
        raise ConfigError(f"[[endpoints]] #{index + 1} must be a table.")
    name = raw.get("name", "")
    if not isinstance(name, str) or not NAME_RE.match(name):
        raise ConfigError(
            f"[[endpoints]] #{index + 1}: name must be lowercase letters, digits, - or _ "
            "(it becomes the URL /v1/<name>)."
        )
    where = f"endpoint {name!r}"
    system = raw.get("system", "")
    if "system_file" in raw:
        system = _read_text(base, raw["system_file"], where)
    template = raw.get("template", "")
    if "template_file" in raw:
        template = _read_text(base, raw["template_file"], where)
    handler = raw.get("handler", "")
    if handler and (template or system):
        raise ConfigError(f"{where}: use either a handler (script) or a template (prompt), not both.")
    if not handler and not template:
        raise ConfigError(f"{where}: needs a template (prompt) or a handler like \"tools.py:run\".")
    if handler and ":" not in handler:
        raise ConfigError(f"{where}: handler must look like \"file.py:function\".")
    output = raw.get("output", "text")
    if output not in ("text", "json"):
        raise ConfigError(f"{where}: output must be \"text\" or \"json\".")
    inputs_raw = raw.get("inputs", {})
    if not isinstance(inputs_raw, dict):
        raise ConfigError(f"{where}: inputs must be a table.")
    inputs = {key: _input(name, key, value) for key, value in inputs_raw.items()}
    for used in PLACEHOLDER_RE.findall(system + "\n" + template):
        if used not in inputs:
            raise ConfigError(f"{where}: the prompt uses {{{{{used}}}}} but there is no input named {used!r}.")
    return Endpoint(
        name=name,
        description=str(raw.get("description", "")),
        system=system,
        template=template,
        handler=handler,
        output=output,
        inputs=inputs,
    )


def _plan(raw: Any, index: int) -> Plan:
    if not isinstance(raw, dict):
        raise ConfigError(f"[[plans]] #{index + 1} must be a table.")
    name = raw.get("name", "")
    if not isinstance(name, str) or not NAME_RE.match(name):
        raise ConfigError(f"[[plans]] #{index + 1}: name must be lowercase letters, digits, - or _.")
    monthly = raw.get("monthly_requests")
    if not isinstance(monthly, int) or monthly < 0:
        raise ConfigError(f"plan {name!r}: monthly_requests must be a whole number (0 or more).")
    per_minute = raw.get("per_minute", 0)
    if not isinstance(per_minute, int) or per_minute < 0:
        raise ConfigError(f"plan {name!r}: per_minute must be a whole number (0 means no limit).")
    return Plan(
        name=name,
        monthly_requests=monthly,
        per_minute=per_minute,
        price=str(raw.get("price", "")),
        description=str(raw.get("description", "")),
    )


def load(path: str | Path = "puesto.toml") -> Config:
    path = Path(path).resolve()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConfigError(f"{path.name} not found. Run `puesto init` to create one.") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path.name} is not valid TOML: {exc}") from exc

    service = _section(data, "service")
    name = service.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ConfigError("[service] needs a name.")

    model_raw = _section(data, "model")
    model = ModelConfig(
        provider=model_raw.get("provider", "mock"),
        name=str(model_raw.get("name", "")),
        api_key_env=str(model_raw.get("api_key_env", "")),
        base_url=str(model_raw.get("base_url", "")),
        temperature=float(model_raw.get("temperature", 0.7)),
        max_output_tokens=int(model_raw.get("max_output_tokens", 512)),
        timeout_seconds=float(model_raw.get("timeout_seconds", 60)),
    )
    if model.provider not in PROVIDERS:
        raise ConfigError(f"[model] provider must be one of {', '.join(PROVIDERS)}.")
    if model.provider in ("openai", "anthropic", "ollama") and not model.name:
        raise ConfigError(f"[model] provider {model.provider!r} needs a model name, e.g. name = \"...\".")

    endpoints_raw = data.get("endpoints", [])
    if not isinstance(endpoints_raw, list) or not endpoints_raw:
        raise ConfigError("Add at least one [[endpoints]] block.")
    endpoints: dict[str, Endpoint] = {}
    for i, raw in enumerate(endpoints_raw):
        endpoint = _endpoint(path.parent, raw, i)
        if endpoint.name in endpoints:
            raise ConfigError(f"Two endpoints are named {endpoint.name!r}.")
        if endpoint.name == "usage":
            raise ConfigError("The endpoint name 'usage' is reserved for /v1/usage.")
        endpoints[endpoint.name] = endpoint

    plans_raw = data.get("plans", [])
    if not isinstance(plans_raw, list) or not plans_raw:
        raise ConfigError("Add at least one [[plans]] block, for example a free plan.")
    plans: dict[str, Plan] = {}
    for i, raw in enumerate(plans_raw):
        plan = _plan(raw, i)
        if plan.name in plans:
            raise ConfigError(f"Two plans are named {plan.name!r}.")
        plans[plan.name] = plan

    limits = _section(data, "limits")
    budget = limits.get("monthly_token_budget", 0)
    if not isinstance(budget, int) or budget < 0:
        raise ConfigError("[limits] monthly_token_budget must be a whole number (0 means no cap).")
    storage = _section(data, "storage")

    return Config(
        path=path,
        name=name.strip(),
        description=str(service.get("description", "")),
        public_url=str(service.get("public_url", "")).rstrip("/"),
        protect_prompt=bool(service.get("protect_prompt", True)),
        model=model,
        endpoints=endpoints,
        plans=plans,
        monthly_token_budget=budget,
        max_input_chars=int(limits.get("max_input_chars", 8000)),
        db=str(storage.get("db", "puesto.db")),
    )
