# Contributing to puesto

Thanks for helping! puesto aims to stay small, dependency-free and easy to read, so that someone who
just started building with AI can understand every line of the server they sell.

## Set up

```bash
git clone https://github.com/victorbarrera1/puesto
cd puesto
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e . ruff
python -m unittest discover -s tests -t .
ruff check src tests scripts
```

puesto needs Python 3.11 or newer and has **no runtime dependencies**. Please keep it that way: use the
standard library, or open an issue first if you think a dependency is worth it.

## Branches

We use git flow:

- `main` holds released versions only. Every release is tagged `vX.Y.Z`.
- `develop` is where the next version comes together.
- Work on a `feature/<short-name>` branch created from `develop`, and open your pull request against
  `develop`.
- Releases go through `release/X.Y.Z`, are merged into `main` and back into `develop`.
- Urgent fixes for a release go through `hotfix/X.Y.Z` from `main`.

Branches are merged with `--no-ff` so the history shows each feature as one unit.

## Commits

One topic per commit: a fix, a feature, a test, a doc change or a formatting change. If the message
needs "and" to describe two things, make two commits.

Messages follow [Conventional Commits](https://www.conventionalcommits.org/):

```
type(scope): what changes
```

Types: `feat`, `fix`, `docs`, `test`, `refactor`, `chore`, `ci`. The maintainer writes messages in
Spanish (`feat(servidor): agrega página de uso`); English is welcome too.

## Pull requests

- Link an issue for anything bigger than a typo, so we can agree on the approach first.
- Add a test that fails without your change.
- Add a line under **Unreleased** in `CHANGELOG.md` if users will notice the change.
- Never commit real API keys, customer data or `puesto.db`.

## Good first contributions

- New model providers (Gemini, Mistral, Cohere) in `src/puesto/providers.py`.
- More deploy targets for `puesto export` (Fly.io, Render blueprints).
- Translations of the customer docs page and error messages.

## Code of conduct

Be kind and assume good intent. Harassment of any kind is not tolerated; the maintainer may remove
comments or block accounts that break this rule.
