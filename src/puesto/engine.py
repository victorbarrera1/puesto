"""The request pipeline shared by the HTTP server and ``puesto try``.

Order of checks: key -> endpoint -> idempotent replay -> inputs -> rate
limit -> monthly quota -> service spend cap -> model or script -> prompt
leak guard -> JSON check. A request is only charged when the customer
gets a good answer.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from .config import PLACEHOLDER_RE, Config, Endpoint, InputSpec
from .providers import Completion, ProviderError, make_provider, run_handler
from .store import Key, Store, month_of, next_month_start

log = logging.getLogger("puesto")
SHINGLE = 8


@dataclass
class Result:
    status: int
    body: dict
    headers: dict[str, str] = field(default_factory=dict)


def error(status: int, code: str, message: str, **extra: Any) -> Result:
    return Result(status, {"error": {"code": code, "message": message, **extra}})


def render(template: str, values: dict) -> str:
    return PLACEHOLDER_RE.sub(lambda m: str(values.get(m.group(1), "")), template)


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


def _shingles(words: list[str]) -> set[tuple[str, ...]]:
    return {tuple(words[i:i + SHINGLE]) for i in range(len(words) - SHINGLE + 1)}


def secret_shingles(endpoint: Endpoint) -> set[tuple[str, ...]]:
    """Word 8-grams of the seller's own prompt text (inputs removed)."""
    found: set[tuple[str, ...]] = set()
    for text in (endpoint.system, endpoint.template):
        for part in PLACEHOLDER_RE.split(text)[::2]:
            found |= _shingles(_words(part))
    return found


def leaks_prompt(output: str, secret: set[tuple[str, ...]]) -> bool:
    return bool(secret) and not secret.isdisjoint(_shingles(_words(output)))


def validate_inputs(endpoint: Endpoint, payload: Any, max_chars: int) -> tuple[dict, list[str]]:
    if not isinstance(payload, dict):
        return {}, ["send a JSON object, for example {\"" + next(iter(endpoint.inputs), "text") + "\": \"...\"}"]
    problems: list[str] = []
    values: dict[str, Any] = {}
    unknown = sorted(set(payload) - set(endpoint.inputs))
    if unknown:
        problems.append("unknown field(s): " + ", ".join(unknown)
                        + (f"; this endpoint takes: {', '.join(endpoint.inputs)}" if endpoint.inputs else ""))
    for name, spec in endpoint.inputs.items():
        if name not in payload or payload[name] is None:
            if spec.required:
                problems.append(f"{name} is required")
            elif spec.default is not None:
                values[name] = spec.default
            continue
        value, problem = _check(spec, payload[name])
        if problem:
            problems.append(problem)
        else:
            values[name] = value
    total = sum(len(str(v)) for v in values.values())
    if total > max_chars:
        problems.append(f"the inputs are {total} characters long; the limit is {max_chars}")
    return values, problems


def _check(spec: InputSpec, value: Any) -> tuple[Any, str]:
    name = spec.name
    if spec.type == "string":
        if not isinstance(value, str):
            return None, f"{name} must be text"
        if spec.max_length is not None and len(value) > spec.max_length:
            return None, f"{name} is {len(value)} characters long; the limit is {spec.max_length}"
    elif spec.type == "boolean":
        if not isinstance(value, bool):
            return None, f"{name} must be true or false"
    else:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None, f"{name} must be a number"
        if spec.type == "integer":
            if isinstance(value, float) and not value.is_integer():
                return None, f"{name} must be a whole number"
            value = int(value)
        if spec.minimum is not None and value < spec.minimum:
            return None, f"{name} must be at least {spec.minimum}"
        if spec.maximum is not None and value > spec.maximum:
            return None, f"{name} must be at most {spec.maximum}"
    if spec.enum is not None and value not in spec.enum:
        return None, f"{name} must be one of: " + ", ".join(map(str, spec.enum))
    return value, ""


def request_hash(endpoint: str, payload: Any) -> str:
    blob = json.dumps([endpoint, payload], sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


class Service:
    def __init__(self, config: Config, store: Store, provider=None, clock=time.time):
        self.config = config
        self.store = store
        self.provider = provider or make_provider(config.model)
        self.clock = clock
        self.secrets = {name: secret_shingles(ep) for name, ep in config.endpoints.items()}

    # auth -----------------------------------------------------------------

    def authenticate(self, raw_key: str | None) -> tuple[Key | None, Result | None]:
        if not raw_key:
            return None, error(401, "missing_key",
                               "Send your API key in the header: Authorization: Bearer pk_...")
        key = self.store.find_key(raw_key.strip())
        if key is None:
            return None, error(401, "invalid_key",
                               "This API key does not exist. Check that you copied all of it.")
        if not key.active:
            return None, error(401, "revoked_key",
                               "This API key was turned off. Contact the seller for a new one.")
        if key.plan not in self.config.plans:
            return None, error(403, "plan_missing",
                               f"Your key is on the plan {key.plan!r}, which this service no longer offers. "
                               "Contact the seller.")
        return key, None

    # running ---------------------------------------------------------------

    def generate(self, endpoint: Endpoint, inputs: dict) -> Completion:
        if endpoint.handler:
            completion = run_handler(self.config, endpoint, inputs)
        else:
            system = render(endpoint.system, inputs)
            prompt = render(endpoint.template, inputs)
            completion = self.provider.complete(endpoint, system, prompt, inputs)
        if endpoint.output == "json" and isinstance(completion.text, str):
            try:
                completion.text = json.loads(_strip_fences(completion.text))
            except json.JSONDecodeError as exc:
                raise BadOutput("the model did not return valid JSON") from exc
        if endpoint.output == "text" and not isinstance(completion.text, str):
            completion.text = json.dumps(completion.text, ensure_ascii=False)
        return completion

    def check_leak(self, endpoint: Endpoint, completion: Completion) -> bool:
        if not self.config.protect_prompt or endpoint.handler:
            return False
        text = completion.text if isinstance(completion.text, str) else json.dumps(completion.text)
        return leaks_prompt(text, self.secrets[endpoint.name])

    def quota(self, key: Key, now: float) -> dict:
        plan = self.config.plans[key.plan]
        used = self.store.counted_in_month(key.id, month_of(now))
        return {
            "plan": plan.name,
            "requests_limit": plan.monthly_requests,
            "requests_used": used,
            "requests_left": max(0, plan.monthly_requests - used),
            "resets_on": next_month_start(now),
        }

    def call(self, raw_key: str | None, endpoint_name: str, payload: Any,
             idempotency_key: str | None = None) -> Result:
        request_id = "req_" + uuid.uuid4().hex[:16]
        result = self._call(raw_key, endpoint_name, payload, idempotency_key)
        result.headers.setdefault("X-Request-Id", request_id)
        if "error" in result.body:
            result.body["error"]["request_id"] = result.headers["X-Request-Id"]
        return result

    def _call(self, raw_key, endpoint_name, payload, idempotency_key) -> Result:
        key, problem = self.authenticate(raw_key)
        if problem:
            return problem
        endpoint = self.config.endpoints.get(endpoint_name)
        if endpoint is None:
            return error(404, "unknown_endpoint",
                         f"There is no endpoint /v1/{endpoint_name}. "
                         f"Available: {', '.join('/v1/' + n for n in self.config.endpoints)}.")

        fingerprint = request_hash(endpoint_name, payload)
        if idempotency_key:
            if len(idempotency_key) > 200:
                return error(400, "invalid_idempotency_key", "Idempotency-Key must be 200 characters or fewer.")
            stored = self.store.get_replay(key.id, idempotency_key)
            if stored is not None:
                if stored["request_hash"] != fingerprint:
                    return error(409, "idempotency_conflict",
                                 "This Idempotency-Key was already used with a different request. "
                                 "Use a new key for a new request.")
                return Result(stored["status"], json.loads(stored["body"]), {"Idempotent-Replayed": "true"})

        inputs, problems = validate_inputs(endpoint, payload, self.config.max_input_chars)
        if problems:
            message = "; ".join(problems)
            return error(422, "invalid_input", message[:1].upper() + message[1:] + ".", problems=problems)

        plan = self.config.plans[key.plan]
        with self.store.lock:
            now = self.clock()
            if plan.per_minute:
                recent = self.store.calls_since(key.id, now - 60)
                if recent >= plan.per_minute:
                    oldest = self.store.oldest_call_since(key.id, now - 60) or now
                    wait = max(1, int(oldest + 60 - now) + 1)
                    result = error(429, "rate_limited",
                                   f"Your {plan.name} plan allows {plan.per_minute} requests per minute. "
                                   f"Try again in {wait} seconds.", retry_after=wait)
                    result.headers["Retry-After"] = str(wait)
                    return result
            quota = self.quota(key, now)
            if quota["requests_left"] <= 0:
                return error(429, "quota_exceeded",
                             f"You used all {plan.monthly_requests} requests of your {plan.name} plan this month. "
                             f"It resets on {quota['resets_on']}, or ask the seller for a bigger plan.",
                             resets_on=quota["resets_on"])
            budget = self.config.monthly_token_budget
            if budget and not endpoint.handler and self.store.tokens_in_month(month_of(now)) >= budget:
                log.warning("monthly_token_budget of %s reached: model calls are paused", budget)
                return error(503, "service_paused",
                             "This service reached its monthly spending limit and is paused. "
                             "You were not charged. The seller has been notified.")
            call_id = self.store.start_call(key.id, endpoint.name, now)

        started = time.perf_counter()
        try:
            completion = self.generate(endpoint, inputs)
        except (ProviderError, BadOutput) as exc:
            latency = int((time.perf_counter() - started) * 1000)
            self.store.finish_call(call_id, "error", False, latency_ms=latency)
            log.error("%s failed: %s", endpoint.name, exc, exc_info=bool(endpoint.handler))
            code = "bad_model_output" if isinstance(exc, BadOutput) else "upstream_error"
            return error(502, code, f"Sorry, {exc}. You were not charged for this request; try again.")
        latency = int((time.perf_counter() - started) * 1000)

        if self.check_leak(endpoint, completion):
            self.store.finish_call(call_id, "blocked", False, completion.tokens_in, completion.tokens_out, latency)
            log.warning("%s: blocked an answer that repeated the seller's prompt", endpoint.name)
            return error(502, "output_blocked",
                         "The answer was blocked because it repeated the service's private instructions. "
                         "You were not charged for this request.")

        self.store.finish_call(call_id, "ok", True, completion.tokens_in, completion.tokens_out, latency)
        quota = self.quota(key, self.clock())
        body = {
            "output": completion.text,
            "usage": {
                "requests_used": quota["requests_used"],
                "requests_left": quota["requests_left"],
                "resets_on": quota["resets_on"],
            },
        }
        result = Result(200, body, {
            "X-Quota-Limit": str(quota["requests_limit"]),
            "X-Quota-Remaining": str(quota["requests_left"]),
        })
        if idempotency_key:
            self.store.save_replay(key.id, idempotency_key, fingerprint, 200,
                                   json.dumps(body, ensure_ascii=False))
        return result

    def usage(self, raw_key: str | None) -> Result:
        key, problem = self.authenticate(raw_key)
        if problem:
            return problem
        now = self.clock()
        plan = self.config.plans[key.plan]
        quota = self.quota(key, now)
        body = {
            "customer": key.name,
            "key": key.prefix + "…",
            **quota,
            "price": plan.price,
            "per_minute": plan.per_minute,
            "by_endpoint": self.store.endpoint_counts(key.id, month_of(now)),
            "recent": self.store.recent_calls(key.id),
        }
        return Result(200, body, {
            "X-Quota-Limit": str(quota["requests_limit"]),
            "X-Quota-Remaining": str(quota["requests_left"]),
        })


class BadOutput(Exception):
    pass


def _strip_fences(text: str) -> str:
    text = text.strip()
    match = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.S)
    return match.group(1) if match else text
