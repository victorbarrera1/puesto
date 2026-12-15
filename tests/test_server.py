import ast
import json
import shlex
import threading
import unittest
import urllib.error
import urllib.request

from puesto.config import Endpoint, InputSpec
from puesto.engine import Service
from puesto.pages import snippets
from puesto.server import make_server
from puesto.store import Store

from .helpers import Project


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.project = Project()
        self.addCleanup(self.project.cleanup)
        config = self.project.config()
        config.name = "Shop <Tools>"
        self.store = Store(":memory:")
        self.service = Service(config, self.store)
        self.server = make_server(self.service, "127.0.0.1", 0, admin_token="admin-secret")
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True).start()
        self.addCleanup(self.stop)
        self.key, _ = self.store.create_key("Acme", "free")

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.store.close()

    def request(self, method, path, body=None, headers=None, raw=None):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, dict(resp.headers), resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers), exc.read().decode("utf-8")

    def auth(self, key=None):
        return {"Authorization": f"Bearer {key or self.key}", "Content-Type": "application/json"}

    def test_call_endpoint(self):
        status, headers, text = self.request("POST", "/v1/echo", {"product": "mug"}, self.auth())
        self.assertEqual(status, 200)
        self.assertEqual(headers["X-Quota-Remaining"], "2")
        self.assertIn("product='mug'", json.loads(text)["output"])

    def test_x_api_key_header_also_works(self):
        status, _, _ = self.request("POST", "/v1/echo", {"product": "m"}, {"X-API-Key": self.key})
        self.assertEqual(status, 200)

    def test_idempotency_header(self):
        headers = {**self.auth(), "Idempotency-Key": "abc"}
        self.request("POST", "/v1/echo", {"product": "m"}, headers)
        status, resp_headers, text = self.request("POST", "/v1/echo", {"product": "m"}, headers)
        self.assertEqual(resp_headers.get("Idempotent-Replayed"), "true")
        self.assertEqual(json.loads(text)["usage"]["requests_used"], 1)

    def test_bad_bodies(self):
        status, _, text = self.request("POST", "/v1/echo", raw=b"{nope", headers=self.auth())
        self.assertEqual((status, json.loads(text)["error"]["code"]), (400, "invalid_json"))
        status, _, _ = self.request("POST", "/v1/echo", raw=b"x" * 70000, headers=self.auth())
        self.assertEqual(status, 413)

    def test_usage_route(self):
        status, _, text = self.request("GET", "/v1/usage", headers=self.auth())
        self.assertEqual((status, json.loads(text)["requests_left"]), (200, 3))
        status, _, _ = self.request("GET", "/v1/usage")
        self.assertEqual(status, 401)

    def test_pages_escape_and_document(self):
        status, headers, page = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers["Content-Type"])
        self.assertIn("Shop &lt;Tools&gt;", page)
        self.assertNotIn("<Tools>", page)
        self.assertIn(f"{self.base}/v1/echo", page)
        self.assertNotIn("careful assistant", page)  # the seller's prompt is private
        status, _, dash = self.request("GET", "/dashboard")
        self.assertIn("/v1/usage", dash)
        status, _, spec = self.request("GET", "/openapi.json")
        spec = json.loads(spec)
        self.assertEqual(spec["paths"]["/v1/data"]["post"]["requestBody"]["content"]["application/json"]
                         ["schema"]["properties"]["n"], {"type": "integer", "minimum": 1, "maximum": 10})
        self.assertNotIn("careful assistant", json.dumps(spec))
        self.assertEqual(self.request("GET", "/health")[0], 200)
        self.assertEqual(self.request("GET", "/missing")[0], 404)

    def test_admin_routes(self):
        status, _, _ = self.request("POST", "/admin/keys", {"name": "B", "plan": "pro"}, self.auth())
        self.assertEqual(status, 401)
        admin = {"Authorization": "Bearer admin-secret"}
        status, _, text = self.request("POST", "/admin/keys", {"name": "B", "plan": "pro"}, admin)
        self.assertEqual(status, 201)
        created = json.loads(text)
        self.assertEqual(self.request("POST", "/v1/echo", {"product": "m"}, self.auth(created["key"]))[0], 200)
        status, _, _ = self.request("POST", f"/admin/keys/{created['prefix']}/plan", {"plan": "free"}, admin)
        self.assertEqual(status, 200)
        self.assertEqual(self.store.find_key(created["key"]).plan, "free")
        status, _, _ = self.request("POST", f"/admin/keys/{created['prefix']}/revoke", {}, admin)
        self.assertEqual(status, 200)
        self.assertEqual(self.request("POST", "/v1/echo", {"product": "m"}, self.auth(created["key"]))[0], 401)
        self.assertEqual(self.request("POST", "/admin/keys", {"name": "C", "plan": "gold"}, admin)[0], 422)

    def test_admin_routes_reject_bodies_that_are_not_objects(self):
        admin = {"Authorization": "Bearer admin-secret"}
        _, created = self.store.create_key("B", "pro")
        for path in ("/admin/keys", f"/admin/keys/{created.prefix}/plan"):
            for raw in (b"[]", b'"pro"'):
                status, _, text = self.request("POST", path, headers=admin, raw=raw)
                self.assertEqual((status, json.loads(text)["error"]["code"]), (422, "invalid_input"), path)


class SnippetTests(unittest.TestCase):
    endpoint = Endpoint(name="e", template="x", inputs={
        "flag": InputSpec("flag", "boolean", required=True),
        "text": InputSpec("text", required=True, description="Mom's mug"),
    })

    def test_python_snippet_is_valid_python(self):
        code = snippets("http://localhost:8000", self.endpoint)["Python"]
        call = next(node for node in ast.walk(ast.parse(code)) if isinstance(node, ast.Call)
                    and getattr(node.func, "attr", "") == "post")
        payload = ast.literal_eval(next(kw.value for kw in call.keywords if kw.arg == "json"))
        self.assertEqual(payload, {"flag": True, "text": "Mom's mug"})

    def test_curl_snippet_survives_apostrophes(self):
        code = snippets("http://localhost:8000", self.endpoint)["curl"]
        args = shlex.split(code.replace("\\\n", " "))
        self.assertEqual(json.loads(args[args.index("-d") + 1]), {"flag": True, "text": "Mom's mug"})


class AdminOffTests(unittest.TestCase):
    def test_admin_routes_off_without_token(self):
        project = Project()
        self.addCleanup(project.cleanup)
        store = Store(":memory:")
        server = make_server(Service(project.config(), store), "127.0.0.1", 0, admin_token="")
        threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
        try:
            req = urllib.request.Request(f"http://127.0.0.1:{server.server_address[1]}/admin/keys",
                                         data=b"{}", method="POST", headers={"Authorization": "Bearer "})
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req, timeout=5)
            self.assertEqual(ctx.exception.code, 404)
            ctx.exception.close()
        finally:
            server.shutdown()
            server.server_close()
            store.close()


if __name__ == "__main__":
    unittest.main()
