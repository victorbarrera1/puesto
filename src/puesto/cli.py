"""Command line: puesto init | check | try | keys | usage | serve | export."""

from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import sys
import time
from pathlib import Path

from . import __version__
from .config import Config, ConfigError, load
from .engine import Service, validate_inputs
from .providers import ProviderError
from .scaffold import docker_files, example_files, write_files
from .store import Store, month_of


def _utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass


def _store(config: Config) -> Store:
    return Store(os.environ.get("PUESTO_DB") or config.db_path())


def _parse_value(text: str):
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


def _one_key(store: Store, prefix: str):
    matches = store.find_by_prefix(prefix)
    if not matches:
        raise SystemExit(f"error: no key starts with {prefix!r}. See `puesto keys list`.")
    if len(matches) > 1:
        raise SystemExit(f"error: {len(matches)} keys start with {prefix!r}; type more of the prefix.")
    return matches[0]


def cmd_init(args) -> int:
    target = Path(args.directory)
    target.mkdir(parents=True, exist_ok=True)
    try:
        written = write_files(target, example_files(), force=args.force)
    except FileExistsError as exc:
        print(f"error: {exc} already exist(s) in {target}. Use --force to overwrite.", file=sys.stderr)
        return 1
    for name in written:
        print(f"  created {target / name}")
    where = "" if str(target) == "." else f"cd {target} && "
    print(f"\nNext: {where}puesto try describe product=\"Ceramic mug\" && puesto serve")
    return 0


def cmd_check(args, config: Config) -> int:
    print(f"ok  {config.name}: {len(config.endpoints)} endpoint(s), {len(config.plans)} plan(s), "
          f"model {config.model.provider}{' ' + config.model.name if config.model.name else ''}")
    warnings = []
    for endpoint in config.endpoints.values():
        kind = f"script {endpoint.handler}" if endpoint.handler else "prompt"
        print(f"    POST /v1/{endpoint.name:<16} {kind}, inputs: {', '.join(endpoint.inputs) or 'none'}")
        if endpoint.handler:
            from .providers import load_handler

            try:
                load_handler(config, endpoint.handler)
            except ProviderError as exc:
                cause = f" ({exc.__cause__})" if exc.__cause__ else ""
                print(f"error: {exc}{cause}", file=sys.stderr)
                return 1
    for plan in config.plans.values():
        print(f"    plan {plan.name:<10} {plan.monthly_requests:>8,} / month  "
              f"{plan.per_minute or '∞'} / minute  {plan.price}")
    model = config.model
    if model.provider in ("openai", "anthropic"):
        env = model.api_key_env or ("OPENAI_API_KEY" if model.provider == "openai" else "ANTHROPIC_API_KEY")
        if not os.environ.get(env):
            warnings.append(f"{env} is not set here; the server needs it to call the model")
    if not config.monthly_token_budget and model.provider != "mock":
        warnings.append("no [limits] monthly_token_budget: a busy customer could run up your model bill")
    for warning in warnings:
        print(f"warn {warning}")
    return 0


def cmd_try(args, config: Config) -> int:
    endpoint = config.endpoints.get(args.endpoint)
    if endpoint is None:
        print(f"error: no endpoint {args.endpoint!r}; try one of {', '.join(config.endpoints)}", file=sys.stderr)
        return 1
    payload = {}
    for pair in args.inputs:
        name, sep, value = pair.partition("=")
        if not sep:
            print(f"error: write inputs as name=value, got {pair!r}", file=sys.stderr)
            return 1
        payload[name] = _parse_value(value) if endpoint.inputs.get(name) and \
            endpoint.inputs[name].type != "string" else value
    inputs, problems = validate_inputs(endpoint, payload, config.max_input_chars)
    if problems:
        print("error: " + "; ".join(problems), file=sys.stderr)
        return 1
    service = Service(config, store=None)  # type: ignore[arg-type]
    started = time.perf_counter()
    try:
        completion = service.generate(endpoint, inputs)
    except Exception as exc:  # noqa: BLE001
        print(f"error: {exc}", file=sys.stderr)
        return 1
    ms = int((time.perf_counter() - started) * 1000)
    out = completion.text if isinstance(completion.text, str) else json.dumps(completion.text, indent=2,
                                                                              ensure_ascii=False)
    print(out)
    leaked = " · BLOCKED: repeats your prompt" if service.check_leak(endpoint, completion) else ""
    print(f"\n— {ms} ms · {completion.tokens_in} tokens in · {completion.tokens_out} out{leaked}", file=sys.stderr)
    return 0


def cmd_keys(args, config: Config) -> int:
    store = _store(config)
    try:
        return _keys(args, config, store)
    finally:
        store.close()


def _keys(args, config: Config, store: Store) -> int:
    if args.keys_cmd == "create":
        if args.plan not in config.plans:
            print(f"error: plan must be one of {', '.join(config.plans)}", file=sys.stderr)
            return 1
        raw, key = store.create_key(args.name, args.plan, args.email or "")
        print(raw)
        print(f"\nKey for {key.name} on plan {key.plan}. Copy it now: it is not stored and "
              "cannot be shown again.", file=sys.stderr)
    elif args.keys_cmd == "list":
        keys = store.list_keys()
        if not keys:
            print("No keys yet. Create one with: puesto keys create --name \"Customer\" --plan free")
        now = time.time()
        for key in keys:
            used = store.counted_in_month(key.id, month_of(now))
            limit = config.plans[key.plan].monthly_requests if key.plan in config.plans else "?"
            state = "active" if key.active else f"revoked {key.revoked_at[:10]}"
            print(f"{key.prefix}…  {key.name:<24} {key.plan:<8} {used:>6}/{limit:<7} {state}  {key.email}")
    elif args.keys_cmd == "revoke":
        key = _one_key(store, args.prefix)
        store.revoke(key.id)
        print(f"Revoked {key.prefix}… ({key.name}). Requests with it now get 401 revoked_key.")
    elif args.keys_cmd == "plan":
        if args.plan not in config.plans:
            print(f"error: plan must be one of {', '.join(config.plans)}", file=sys.stderr)
            return 1
        key = _one_key(store, args.prefix)
        store.set_plan(key.id, args.plan)
        print(f"{key.prefix}… ({key.name}) is now on plan {args.plan}.")
    return 0


def cmd_usage(args, config: Config) -> int:
    store = _store(config)
    month = args.month or month_of(time.time())
    try:
        rows = store.report(month)
    finally:
        store.close()
    if args.csv:
        writer = csv.writer(sys.stdout, lineterminator="\n")
        writer.writerow(["month", "key", "customer", "email", "plan", "price", "charged_requests",
                         "free_failures", "tokens_in", "tokens_out"])
        for r in rows:
            price = config.plans[r["plan"]].price if r["plan"] in config.plans else ""
            writer.writerow([month, r["prefix"], r["name"], r["email"], r["plan"], price, r["charged"],
                             r["not_charged"], r["tokens_in"], r["tokens_out"]])
        return 0
    print(f"Usage for {month}")
    total = 0
    for r in rows:
        total += r["tokens_in"] + r["tokens_out"]
        print(f"  {r['prefix']}…  {r['name']:<18} {r['plan']:<6} {r['charged']:>5} charged "
              f"{r['not_charged']:>3} free failures {r['tokens_in'] + r['tokens_out']:>8,} tokens")
    budget = config.monthly_token_budget
    print(f"Total tokens: {total:,}" + (f" of {budget:,} budget ({100 * total / budget:.1f}%)" if budget else ""))
    return 0


def cmd_serve(args, config: Config) -> int:
    from .server import ADMIN_ENV, make_server

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    store = _store(config)
    service = Service(config, store)
    host = args.host or os.environ.get("PUESTO_HOST", "127.0.0.1")
    port = args.port or int(os.environ.get("PORT", "8000"))
    server = make_server(service, host, port)
    shown = "localhost" if host in ("0.0.0.0", "127.0.0.1") else host
    print(f"{config.name} is open at http://{shown}:{port}  (docs /, usage page /dashboard)", file=sys.stderr)
    if not os.environ.get(ADMIN_ENV):
        print(f"Admin routes are off; set {ADMIN_ENV} to create keys over HTTP.", file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        store.close()
    return 0


def cmd_export(args) -> int:
    target = Path(args.directory)
    try:
        written = write_files(target, docker_files(), force=args.force)
    except FileExistsError as exc:
        print(f"error: {exc} already exist(s). Use --force to overwrite.", file=sys.stderr)
        return 1
    for name in written:
        print(f"  created {target / name}")
    print("\nRun it:  docker build -t my-api . && docker run -p 8000:8000 -v puesto-data:/data my-api\n"
          "Deploy:  any host that builds a Dockerfile (Railway, Render, Fly.io). Mount a volume at /data\n"
          "         so keys and usage survive restarts, and set your model key as a secret.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="puesto",
                                     description="Turn an AI prompt or script into an API you can sell.")
    parser.add_argument("--version", action="version", version=f"puesto {__version__}")
    parser.add_argument("-c", "--config", default="puesto.toml", help="config file (default: puesto.toml)")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init", help="create an example project")
    p.add_argument("directory", nargs="?", default=".")
    p.add_argument("--force", action="store_true")

    sub.add_parser("check", help="validate puesto.toml and show what will be served")

    p = sub.add_parser("try", help="run one endpoint locally (no key, not counted)")
    p.add_argument("endpoint")
    p.add_argument("inputs", nargs="*", metavar="name=value")

    keys = sub.add_parser("keys", help="create, list and revoke customer keys")
    ksub = keys.add_subparsers(dest="keys_cmd", required=True)
    p = ksub.add_parser("create")
    p.add_argument("--name", required=True, help="customer name")
    p.add_argument("--plan", required=True)
    p.add_argument("--email")
    ksub.add_parser("list")
    p = ksub.add_parser("revoke")
    p.add_argument("prefix", help="key prefix shown by `keys list`, e.g. pk_AbC123")
    p = ksub.add_parser("plan", help="move a key to another plan")
    p.add_argument("prefix")
    p.add_argument("plan")

    p = sub.add_parser("usage", help="usage per customer, for invoicing")
    p.add_argument("--month", help="YYYY-MM (default: this month, UTC)")
    p.add_argument("--csv", action="store_true")

    p = sub.add_parser("serve", help="start the API server")
    p.add_argument("--host", help="default 127.0.0.1, or $PUESTO_HOST")
    p.add_argument("--port", type=int, help="default $PORT or 8000")

    p = sub.add_parser("export", help="write deploy files")
    p.add_argument("target", choices=["docker"])
    p.add_argument("directory", nargs="?", default=".")
    p.add_argument("--force", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    _utf8()
    args = build_parser().parse_args(argv)
    if args.command == "init":
        return cmd_init(args)
    if args.command == "export":
        return cmd_export(args)
    try:
        config = load(args.config)
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    handlers = {"check": cmd_check, "try": cmd_try, "keys": cmd_keys, "usage": cmd_usage, "serve": cmd_serve}
    return handlers[args.command](args, config)
