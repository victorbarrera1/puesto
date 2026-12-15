"""Public pages: the docs page, the customer usage page and OpenAPI."""

from __future__ import annotations

import html
import json

from . import __version__
from .config import Config, Endpoint

JSON_TYPES = {"string": "string", "integer": "integer", "number": "number", "boolean": "boolean"}

STYLE = """
:root{color-scheme:light dark;--fg:#1d1d1f;--muted:#6b6b70;--line:#d9d9de;--card:#f6f6f8;--accent:#0b6e4f}
@media(prefers-color-scheme:dark){:root{--fg:#ececf0;--muted:#a0a0a8;--line:#3a3a40;--card:#1e1e22;--accent:#4cc39a}}
*{box-sizing:border-box}body{font:16px/1.55 system-ui,-apple-system,Segoe UI,sans-serif;color:var(--fg);
max-width:880px;margin:0 auto;padding:32px 20px 64px}h1{margin:0 0 4px;font-size:30px}h2{margin-top:40px}
.muted{color:var(--muted)}a{color:var(--accent)}code,pre{font:14px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace}
pre{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:14px;overflow:auto}
table{border-collapse:collapse;width:100%;margin:8px 0}th,td{border-bottom:1px solid var(--line);padding:8px 6px;
text-align:left;vertical-align:top}th{font-weight:600}.card{background:var(--card);border:1px solid var(--line);
border-radius:10px;padding:16px 18px;margin:12px 0}.pill{display:inline-block;border:1px solid var(--line);
border-radius:99px;padding:0 10px;font-size:13px;color:var(--muted)}input,button{font:inherit;padding:8px 12px;
border-radius:8px;border:1px solid var(--line);background:transparent;color:var(--fg)}button{cursor:pointer;
background:var(--accent);border-color:var(--accent);color:#fff}.bar{height:12px;border-radius:99px;
background:var(--line);overflow:hidden}.bar>div{height:100%;background:var(--accent)}
.big{font-size:34px;font-weight:650}footer{margin-top:48px;font-size:13px}
"""


def _e(value) -> str:
    return html.escape(str(value), quote=True)


def _title(name: str) -> str:
    return name if name.lower().endswith("api") else name + " API"


def example_payload(endpoint: Endpoint) -> dict:
    example = {}
    for name, spec in endpoint.inputs.items():
        if spec.default is not None and not spec.required:
            continue
        if spec.enum:
            example[name] = spec.enum[0]
        elif spec.type == "string":
            example[name] = spec.description or f"your {name}"
        elif spec.type == "boolean":
            example[name] = True
        else:
            example[name] = int(spec.minimum or 1) if spec.type == "integer" else float(spec.minimum or 1)
    return example


def snippets(base_url: str, endpoint: Endpoint) -> dict[str, str]:
    url = f"{base_url}/v1/{endpoint.name}"
    payload = json.dumps(example_payload(endpoint), ensure_ascii=False)
    shell_payload = payload.replace("'", "'\\''")  # safe inside single quotes in a shell
    pretty = json.dumps(example_payload(endpoint), ensure_ascii=False, indent=2)
    return {
        "curl": (f"curl {url} \\\n  -H \"Authorization: Bearer $API_KEY\" \\\n"
                 f"  -H \"Content-Type: application/json\" \\\n  -d '{shell_payload}'"),
        "Python": ("import os, requests\n\n"
                   f"r = requests.post(\n    \"{url}\",\n"
                   "    headers={\"Authorization\": f\"Bearer {os.environ['API_KEY']}\"},\n"
                   f"    json={example_payload(endpoint)!r},\n    timeout=60,\n)\nprint(r.json()[\"output\"])"),
        "JavaScript": (f"const r = await fetch(\"{url}\", {{\n  method: \"POST\",\n"
                       "  headers: {\n    \"Authorization\": `Bearer ${process.env.API_KEY}`,\n"
                       "    \"Content-Type\": \"application/json\",\n  },\n"
                       f"  body: JSON.stringify({pretty.replace(chr(10), chr(10) + '  ')}),\n}});\n"
                       "console.log((await r.json()).output);"),
    }


def docs_page(config: Config, base_url: str) -> str:
    parts = [
        "<!doctype html><html lang=en><head><meta charset=utf-8>",
        "<meta name=viewport content='width=device-width,initial-scale=1'>",
        f"<title>{_e(_title(config.name))}</title><style>{STYLE}</style></head><body>",
        f"<h1>{_e(config.name)}</h1>",
        f"<p class=muted>{_e(config.description)}</p>" if config.description else "",
        "<p><a href='/dashboard'>Check your usage</a> · <a href='/openapi.json'>OpenAPI</a></p>",
        "<h2>Authentication</h2>",
        "<p>Every request needs your API key in the <code>Authorization</code> header. "
        "Each successful answer counts as one request. Failed answers are free.</p>",
        "<pre>Authorization: Bearer pk_...</pre>",
        "<p>Retrying after a timeout? Send the same <code>Idempotency-Key</code> header "
        "and you get the first answer again without being charged twice.</p>",
        "<h2>Plans</h2><table><tr><th>Plan</th><th>Requests per month</th><th>Per minute</th><th>Price</th></tr>",
    ]
    for plan in config.plans.values():
        parts.append(f"<tr><td>{_e(plan.name)}<div class=muted>{_e(plan.description)}</div></td>"
                     f"<td>{plan.monthly_requests:,}</td><td>{plan.per_minute or 'no limit'}</td>"
                     f"<td>{_e(plan.price or '-')}</td></tr>")
    parts.append("</table><h2>Endpoints</h2>")
    for endpoint in config.endpoints.values():
        parts.append(f"<div class=card><h3><code>POST /v1/{_e(endpoint.name)}</code> "
                     f"<span class=pill>{'JSON' if endpoint.output == 'json' else 'text'} output</span></h3>")
        if endpoint.description:
            parts.append(f"<p>{_e(endpoint.description)}</p>")
        if endpoint.inputs:
            parts.append("<table><tr><th>Field</th><th>Type</th><th>Notes</th></tr>")
            for spec in endpoint.inputs.values():
                notes = [spec.description] if spec.description else []
                notes.append("required" if spec.required else f"optional, default {spec.default!r}"
                             if spec.default is not None else "optional")
                if spec.enum:
                    notes.append("one of: " + ", ".join(map(str, spec.enum)))
                if spec.max_length:
                    notes.append(f"up to {spec.max_length} characters")
                parts.append(f"<tr><td><code>{_e(spec.name)}</code></td><td>{_e(spec.type)}</td>"
                             f"<td>{_e('; '.join(notes))}</td></tr>")
            parts.append("</table>")
        for lang, code in snippets(base_url, endpoint).items():
            parts.append(f"<p class=muted>{lang}</p><pre>{_e(code)}</pre>")
        parts.append("</div>")
    parts.append(
        "<h2>Errors</h2><p>Errors come back as JSON with a code and a plain-English message, "
        "for example:</p><pre>{\"error\": {\"code\": \"quota_exceeded\", \"message\": \"You used all 50 "
        "requests of your free plan this month. It resets on 2027-01-01, or ask the seller for a bigger "
        "plan.\"}}</pre><table><tr><th>HTTP</th><th>code</th></tr>"
        "<tr><td>401</td><td>missing_key, invalid_key, revoked_key</td></tr>"
        "<tr><td>404</td><td>unknown_endpoint</td></tr>"
        "<tr><td>409</td><td>idempotency_conflict</td></tr>"
        "<tr><td>422</td><td>invalid_input</td></tr>"
        "<tr><td>429</td><td>rate_limited (see Retry-After), quota_exceeded</td></tr>"
        "<tr><td>502</td><td>upstream_error, bad_model_output, output_blocked (never charged)</td></tr>"
        "<tr><td>503</td><td>service_paused (never charged)</td></tr></table>"
        f"<footer class=muted>Served by puesto {__version__}</footer></body></html>"
    )
    return "".join(parts)


def dashboard_page(config: Config) -> str:
    script = r"""
const $ = (id) => document.getElementById(id);
async function load(key) {
  const r = await fetch('/v1/usage', {headers: {Authorization: 'Bearer ' + key}});
  const data = await r.json();
  if (!r.ok) { $('out').innerHTML = '<p>' + esc(data.error.message) + '</p>'; return; }
  sessionStorage.setItem('puesto_key', key);
  const pct = data.requests_limit ? Math.min(100, 100 * data.requests_used / data.requests_limit) : 100;
  let rows = data.recent.map(c => `<tr><td>${esc(c.at)}</td><td>${esc(c.endpoint)}</td><td>${esc(c.status)}`
    + `</td><td>${c.charged ? 'yes' : 'no'}</td><td>${c.latency_ms} ms</td></tr>`).join('');
  $('out').innerHTML = `<div class=card><p>${esc(data.customer)} · plan <b>${esc(data.plan)}</b>`
    + `${data.price ? ' · ' + esc(data.price) : ''}</p><div class=big>${data.requests_left.toLocaleString()}`
    + ` requests left</div><p class=muted>${data.requests_used.toLocaleString()} of `
    + `${data.requests_limit.toLocaleString()} used this month · resets on ${esc(data.resets_on)}`
    + `${data.per_minute ? ' · up to ' + data.per_minute + ' per minute' : ''}</p>`
    + `<div class=bar><div style="width:${pct}%"></div></div></div>`
    + `<h2>Recent requests</h2><table><tr><th>When (UTC)</th><th>Endpoint</th><th>Result</th>`
    + `<th>Charged</th><th>Time</th></tr>${rows || '<tr><td colspan=5>None yet</td></tr>'}</table>`;
}
const ENT = {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'};
function esc(s) { return String(s).replace(/[&<>"']/g, c => ENT[c]); }
$('f').addEventListener('submit', (e) => { e.preventDefault(); load($('k').value.trim()); });
const saved = sessionStorage.getItem('puesto_key'); if (saved) { $('k').value = saved; load(saved); }
"""
    return (
        "<!doctype html><html lang=en><head><meta charset=utf-8>"
        "<meta name=viewport content='width=device-width,initial-scale=1'>"
        f"<title>Usage · {_e(config.name)}</title><style>{STYLE}</style></head><body>"
        f"<h1>Your usage</h1><p class=muted>{_e(config.name)} · <a href='/'>API docs</a></p>"
        "<form id=f><input id=k type=password placeholder='pk_...' size=40 autocomplete=off "
        "aria-label='API key'> <button>Show usage</button></form><div id=out></div>"
        "<p class=muted>Your key stays in this browser tab and is only sent to this server.</p>"
        f"<script>{script}</script></body></html>"
    )


def openapi(config: Config, base_url: str) -> dict:
    error_ref = {"$ref": "#/components/schemas/Error"}
    paths: dict = {}
    for endpoint in config.endpoints.values():
        props, required = {}, []
        for spec in endpoint.inputs.values():
            prop: dict = {"type": JSON_TYPES[spec.type]}
            if spec.description:
                prop["description"] = spec.description
            if spec.enum:
                prop["enum"] = spec.enum
            if spec.default is not None:
                prop["default"] = spec.default
            if spec.max_length is not None:
                prop["maxLength"] = spec.max_length
            if spec.minimum is not None:
                prop["minimum"] = spec.minimum
            if spec.maximum is not None:
                prop["maximum"] = spec.maximum
            props[spec.name] = prop
            if spec.required:
                required.append(spec.name)
        schema = {"type": "object", "properties": props, "additionalProperties": False}
        if required:
            schema["required"] = required
        output = {"type": "object"} if endpoint.output == "json" else {"type": "string"}
        paths[f"/v1/{endpoint.name}"] = {"post": {
            "operationId": endpoint.name.replace("-", "_"),
            "summary": endpoint.description or endpoint.name,
            "parameters": [{"name": "Idempotency-Key", "in": "header", "required": False,
                            "schema": {"type": "string", "maxLength": 200}}],
            "requestBody": {"required": True, "content": {"application/json": {"schema": schema}}},
            "responses": {
                "200": {"description": "Answer", "content": {"application/json": {"schema": {
                    "type": "object", "properties": {"output": output,
                                                     "usage": {"$ref": "#/components/schemas/Usage"}}}}}},
                **{code: {"description": desc, "content": {"application/json": {"schema": error_ref}}}
                   for code, desc in (("401", "Missing or bad key"), ("422", "Invalid input"),
                                      ("429", "Rate limit or monthly quota reached"),
                                      ("502", "Model failed (not charged)"))},
            },
        }}
    paths["/v1/usage"] = {"get": {"operationId": "usage", "summary": "Your plan and how much you used",
                                  "responses": {"200": {"description": "Usage"}}}}
    return {
        "openapi": "3.1.0",
        "info": {"title": config.name, "description": config.description, "version": __version__},
        "servers": [{"url": base_url}],
        "security": [{"bearer": []}],
        "paths": paths,
        "components": {
            "securitySchemes": {"bearer": {"type": "http", "scheme": "bearer"}},
            "schemas": {
                "Usage": {"type": "object", "properties": {
                    "requests_used": {"type": "integer"}, "requests_left": {"type": "integer"},
                    "resets_on": {"type": "string", "format": "date"}}},
                "Error": {"type": "object", "properties": {"error": {"type": "object", "properties": {
                    "code": {"type": "string"}, "message": {"type": "string"},
                    "request_id": {"type": "string"}}}}},
            },
        },
    }
