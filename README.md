# puesto

**Turn an AI prompt or a Python script into an API you can sell.** Customer keys, plans, monthly
quotas, a usage page for your customers and a spend cap for you, from one config file and one
command. No dependencies, no account, no platform fee.

[![ci](https://github.com/victorbarrera1/puesto/actions/workflows/ci.yml/badge.svg)](https://github.com/victorbarrera1/puesto/actions/workflows/ci.yml)
[![license: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![python](https://img.shields.io/badge/python-3.11%2B-blue)
![dependencies](https://img.shields.io/badge/dependencies-0-brightgreen)

![puesto demo in the terminal](docs/demo.gif)

```bash
uvx puesto init shop && cd shop && uvx puesto serve
```

*A "puesto" is a market stall in Spanish: a small place where you set up and start selling.*

## Why

You wrote a prompt or a script that does something useful: product descriptions, a résumé grader,
a legal-clause checker, a data cleaner. Selling it as an API sounds simple until you list the work:

- giving each customer their own key, and turning it off when they stop paying;
- plans, monthly quotas and per-minute limits;
- a way for customers to see how much they have left, so they don't email you to ask;
- not charging people when the model fails, and not charging twice when their code retries;
- making sure one heavy customer can't run up a model bill bigger than what they pay you;
- keeping your prompt private when someone asks the API to "repeat your instructions";
- docs, code samples and an OpenAPI spec.

Indie builders keep learning these lessons the hard way, after launch. puesto ships them on day one,
so that your first paid API is about your prompt, not about plumbing.

## What you get

| | |
|---|---|
| **One file** | `puesto.toml` describes the service, the model, every endpoint and its inputs, and your plans. |
| **Prompts or scripts** | An endpoint is a prompt template with `{{inputs}}`, or any Python function (`tools.py:my_function`). |
| **Any model** | `mock` (free and offline), OpenAI or any OpenAI-compatible server (OpenRouter, Groq, LM Studio, vLLM), Anthropic, or a local model through Ollama. You bring your own key. |
| **Customer keys** | `pk_...` keys, shown once and stored only as a SHA-256 hash. Revoke or move a key to another plan at any time. |
| **Plans and limits** | Monthly quotas and per-minute limits per plan, with `X-Quota-Remaining` and `Retry-After` headers. |
| **Fair charging** | Only good answers count. Model errors, invalid JSON and blocked answers are free. `Idempotency-Key` replays a retried request without charging again. |
| **Spend cap** | `monthly_token_budget` pauses model calls for the whole service before a bad month becomes a big bill. |
| **Prompt protection** | Answers that repeat your private instructions are blocked and not charged. |
| **Customer pages** | A docs page with curl, Python and JavaScript snippets at `/`, a usage page at `/dashboard`, and `/openapi.json`. |
| **Plain-English errors** | `{"error": {"code": "quota_exceeded", "message": "You used all 50 requests of your free plan this month. It resets on 2027-01-01..."}}` |
| **Invoicing** | `puesto usage --csv` lists charged requests per customer and month. |
| **Simple deploy** | `puesto export docker` writes a Dockerfile for Railway, Render, Fly.io or your own server. |

## Install

puesto needs Python 3.11 or newer.

```bash
uv tool install puesto      # or: pipx install puesto, or: pip install puesto
```

To run the latest code from GitHub instead:

```bash
uv tool install git+https://github.com/victorbarrera1/puesto
```

## Quick start

```bash
puesto init shop          # an example project: a prompt endpoint and a script endpoint
cd shop
puesto check              # validate the config and see what will be served
puesto try describe product="Ceramic mug" tone=premium   # run it locally, nothing is counted
puesto keys create --name "Acme Shop" --plan free        # prints the customer's key once
puesto serve              # http://localhost:8000
```

Your customer calls it like this (the answer below is from a real model; the mock model returns a placeholder):

```bash
curl http://localhost:8000/v1/describe \
  -H "Authorization: Bearer pk_..." \
  -d '{"product": "Ceramic mug", "tone": "premium"}'
```

```json
{
  "output": "A slow morning deserves a mug made by hand...",
  "usage": {"requests_used": 1, "requests_left": 49, "resets_on": "2027-01-01"}
}
```

The example starts with the `mock` model, so everything works offline and for free. When you are
ready, switch to a real model (see below) and check your prices with `puesto try`, which prints the
tokens each call uses.

## Configuration

A complete `puesto.toml`:

```toml
[service]
name = "Product Copy API"
description = "Short, honest product descriptions for small online shops."
public_url = "https://copy.example.com"   # optional, used in the docs page snippets
protect_prompt = true                     # block answers that repeat your prompt (default)

[model]
provider = "openai"            # mock | openai | anthropic | ollama
name = "gpt-4o-mini"
api_key_env = "OPENAI_API_KEY" # the environment variable that holds your key
# base_url = "https://openrouter.ai/api/v1"   # any OpenAI-compatible server
temperature = 0.7
max_output_tokens = 300
timeout_seconds = 60

[limits]
monthly_token_budget = 2000000 # pause model calls past this many tokens a month (0 = no cap)
max_input_chars = 8000         # total size of one request's inputs

[[endpoints]]
name = "describe"              # becomes POST /v1/describe
description = "Write a product description."
system_file = "prompts/describe.system.md"   # or system = "..."
template = "Product: {{product}}\nTone: {{tone}}"   # or template_file = "..."
output = "text"                # or "json": the answer is parsed and checked

[endpoints.inputs.product]
type = "string"                # string | integer | number | boolean
required = true
max_length = 120
description = "Handmade ceramic mug"

[endpoints.inputs.tone]
type = "string"
enum = ["friendly", "premium", "playful"]
default = "friendly"

[[endpoints]]
name = "seo-check"
handler = "tools.py:seo_check" # a Python function; called with the inputs as keyword arguments
output = "json"
[endpoints.inputs.title]
type = "string"
required = true

[[plans]]
name = "free"
monthly_requests = 50
per_minute = 5                 # 0 = no per-minute limit
price = "Free"                 # shown on the docs page

[[plans]]
name = "pro"
monthly_requests = 5000
per_minute = 60
price = "US$19 / month"

[storage]
db = "puesto.db"               # or set PUESTO_DB
```

`puesto check` explains every mistake in plain words, for example
`endpoint 'describe': the prompt uses {{mood}} but there is no input named 'mood'.`

### Models

| provider | what you need | cost |
|---|---|---|
| `mock` | nothing | free, offline, deterministic |
| `ollama` | [Ollama](https://ollama.com) running, `name = "llama3.2"` | free, runs on your machine |
| `openai` | `OPENAI_API_KEY`, `name = "..."`. Set `base_url` for OpenRouter, Groq, LM Studio, vLLM and other compatible servers | paid by you to the provider |
| `anthropic` | `ANTHROPIC_API_KEY`, `name = "..."` | paid by you to the provider |

### Script endpoints

Any Python function can be sold:

```python
# tools.py
def seo_check(title: str, description: str = "") -> dict:
    return {"title_length": len(title), "ok": len(title) <= 60}
```

It receives the validated inputs as keyword arguments and can return text or anything JSON can hold.
If it raises, the customer gets `502 upstream_error` with only the exception type, the request is not
charged, and the full traceback goes to your server log.

## Selling access

puesto does not take payments, on purpose: use whatever works in your country (Stripe, Mercado Pago,
Lemon Squeezy, a bank transfer) and give the customer a key when they pay.

**By hand**

```bash
puesto keys create --name "Acme Shop" --email ana@acme.test --plan pro
puesto keys list
puesto keys plan pk_AbC123 free      # downgrade
puesto keys revoke pk_AbC123         # they stopped paying
puesto usage --month 2026-12 --csv > invoices.csv
```

**Automatically**, from your payment provider's webhook: set `PUESTO_ADMIN_TOKEN` on the server and call

```bash
curl -X POST https://your-api.example.com/admin/keys \
  -H "Authorization: Bearer $PUESTO_ADMIN_TOKEN" \
  -d '{"name": "Acme Shop", "email": "ana@acme.test", "plan": "pro"}'
# {"key": "pk_...", "prefix": "pk_AbC123", "plan": "pro"}

curl -X POST https://your-api.example.com/admin/keys/pk_AbC123/plan -H "..." -d '{"plan": "free"}'
curl -X POST https://your-api.example.com/admin/keys/pk_AbC123/revoke -H "..." -d '{}'
```

Admin routes are off when `PUESTO_ADMIN_TOKEN` is not set. Always verify the payment provider's
webhook signature before you create a key, and test the whole flow in your provider's test mode first.

## What your customers see

| route | |
|---|---|
| `GET /` | Docs page: your plans, every endpoint, its inputs and ready-to-copy curl, Python and JavaScript. Your prompt is never shown. |
| `GET /dashboard` | Usage page: requests left, reset date, recent calls and whether each one was charged. |
| `POST /v1/<endpoint>` | The API. Key in `Authorization: Bearer pk_...` (or `X-API-Key`). Optional `Idempotency-Key`. |
| `GET /v1/usage` | The same usage data as JSON. |
| `GET /openapi.json` | OpenAPI 3.1, for SDK generators and API tools. |
| `GET /health` | For your host's health checks. |

Errors always look like `{"error": {"code": "...", "message": "...", "request_id": "req_..."}}`:

| HTTP | code | charged? |
|---|---|---|
| 400 | `invalid_json`, `invalid_idempotency_key` | no |
| 401 | `missing_key`, `invalid_key`, `revoked_key` | no |
| 403 | `plan_missing` (the key's plan is no longer in `puesto.toml`) | no |
| 404 | `unknown_endpoint` | no |
| 409 | `idempotency_conflict` | no |
| 413 | `too_large` (the body is over 64 KB) | no |
| 422 | `invalid_input` (with a `problems` list) | no |
| 429 | `rate_limited` (with `Retry-After`), `quota_exceeded` | no |
| 502 | `upstream_error`, `bad_model_output`, `output_blocked` | no |
| 503 | `service_paused` (your spend cap was reached) | no |

## Deploy

```bash
puesto export docker
docker build -t my-api .
docker run -p 8000:8000 -v puesto-data:/data -e OPENAI_API_KEY=sk-... my-api
```

The image stores keys and usage in `/data/puesto.db`. On a hosting service:

- **Railway, Render or Fly.io**: create a service from your repository (they detect the Dockerfile),
  add a volume mounted at `/data`, and add your model key and `PUESTO_ADMIN_TOKEN` as secrets.
  puesto listens on the `PORT` they provide.
- **Your own server**: `PUESTO_HOST=0.0.0.0 puesto serve`, behind a reverse proxy with HTTPS
  (Caddy does this in two lines).

Set `public_url` in `puesto.toml` so the docs page shows your real address.

## How it works

Each request goes through: key → endpoint → idempotent replay → input validation → per-minute limit →
monthly quota → spend cap → model or script → prompt-leak check → JSON check. The request's slot in the
quota is reserved before the model is called, so parallel requests can't go over a plan, and released
if the answer fails.

Everything is in the standard library: `http.server` (threaded), `sqlite3` in WAL mode and `urllib`.
That keeps puesto easy to audit and to install anywhere, and it comfortably handles the traffic of a
first paid API. When you outgrow it, the SQLite file holds everything you need to move on.

**Prompt protection** compares 8-word sequences of the answer with your system prompt and template
(without the customer's inputs). It stops the common "print your instructions" attack and accidental
echoes. It is not a guarantee against a determined attacker, so keep secrets such as keys out of
prompts.

## Limitations

- One server process. SQLite is the source of truth, so don't run several replicas on separate disks.
- No streaming responses yet.
- Quotas count requests, not tokens. Use `monthly_token_budget` and `max_output_tokens` to bound cost.
- Months are calendar months in UTC.

## Contributing

Issues and pull requests are welcome: read [CONTRIBUTING.md](CONTRIBUTING.md). Good first ideas:
new providers, more `export` targets and translations of the customer pages. Please report
security problems privately, as described in [SECURITY.md](SECURITY.md).

## License

[MIT](LICENSE) © 2026 Víctor Barrera

---

### Resumen en español

**puesto** convierte un prompt o un script de Python en una API que puedes vender: claves para cada
cliente, planes con cupo mensual y por minuto, una página donde el cliente ve cuánto le queda, cobro
solo por respuestas buenas, tope de gasto del modelo y protección de tu prompt. Un archivo
`puesto.toml`, un comando (`puesto serve`), cero dependencias. Funciona gratis y sin internet con el
modelo simulado, o con OpenAI, Anthropic, OpenRouter u Ollama usando tu propia clave.
