# Security

puesto sits between paying customers and your model provider, so security reports matter a lot.

**Please do not open a public issue for a security problem.** Use
[GitHub private vulnerability reporting](https://github.com/victorbarrera1/puesto/security/advisories/new)
instead. You should get an answer within a week.

## What puesto does to keep you safe

- Customer keys are shown once and stored only as a SHA-256 hash.
- Your model API key stays in an environment variable on the server and is never sent to customers.
- Errors from your scripts reach customers only as the exception type, never its message.
- Answers that repeat your private prompt are blocked (`protect_prompt`).
- `monthly_token_budget` pauses model calls before a bad month turns into a big bill.
- Admin routes are off unless `PUESTO_ADMIN_TOKEN` is set, and compare the token in constant time.

## Supported versions

Only the latest release gets fixes while puesto is below 1.0.
