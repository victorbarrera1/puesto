# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Fixed

- A script endpoint whose file fails to import now answers `502 upstream_error` and is not charged,
  instead of dropping the connection and counting the request. `puesto check` shows the import error.
- A model provider that closes the connection without answering now gives `502 upstream_error`,
  not charged, instead of a dropped connection and a counted request.
- Admin routes answer `422 invalid_input` when the body is JSON but not an object, instead of
  dropping the connection.
- `invalid_input` messages keep their capitals ("JSON", enum values such as "English") instead of
  being lowercased.
- The docs page's Python example writes booleans as `True`/`False`, and its curl example escapes
  apostrophes, so both run as copied.

## [0.1.0] - 2026-12-15

### Added

- `puesto.toml`: describe your service, model, endpoints, inputs and plans in one file.
- Prompt endpoints with `{{input}}` templates, and script endpoints that call any Python function.
- Model providers: `mock` (free and offline), OpenAI and any OpenAI-compatible server, Anthropic, and Ollama.
- Customer API keys stored as SHA-256 hashes, with plans, monthly quotas and per-minute limits.
- Customers are only charged for good answers: model errors, bad JSON and blocked answers are free.
- `Idempotency-Key` support, so a retried request is never charged twice.
- `monthly_token_budget` spend cap that pauses model calls for the whole service.
- Prompt protection that blocks answers repeating the seller's private instructions.
- Plain-English JSON errors with stable codes, `X-Quota-*`, `Retry-After` and `X-Request-Id` headers.
- Public docs page with curl, Python and JavaScript snippets, a customer usage page at `/dashboard`,
  `/v1/usage`, `/openapi.json` and `/health`.
- Admin HTTP routes to create keys, change plans and revoke keys (for payment webhooks).
- CLI: `init`, `check`, `try`, `keys create|list|plan|revoke`, `usage` (with `--csv` for invoicing),
  `serve` and `export docker`.

[Unreleased]: https://github.com/victorbarrera1/puesto/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/victorbarrera1/puesto/releases/tag/v0.1.0
