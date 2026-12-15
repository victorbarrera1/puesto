import json
import os
import socket
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from puesto.config import Endpoint, ModelConfig
from puesto.providers import (
    AnthropicProvider,
    MockProvider,
    OllamaProvider,
    OpenAIProvider,
    ProviderError,
    make_provider,
)


class FakeModelServer:
    """Speaks just enough of the OpenAI and Anthropic APIs."""

    def __init__(self, status=200):
        self.requests = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append((self.path, dict(self.headers), body))
                if status != 200:
                    data = {"error": "rate limited upstream"}
                elif self.path.endswith("/chat/completions"):
                    data = {"choices": [{"message": {"content": "hola"}}],
                            "usage": {"prompt_tokens": 12, "completion_tokens": 3}}
                else:
                    data = {"content": [{"type": "text", "text": "hello"}],
                            "usage": {"input_tokens": 20, "output_tokens": 4}}
                raw = json.dumps(data).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


ENDPOINT = Endpoint(name="e", template="x")


class ClosingServer:
    """Accepts a connection and closes it without answering."""

    def __init__(self):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen()
        self.url = f"http://127.0.0.1:{self.sock.getsockname()[1]}"
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            conn.recv(65536)
            conn.close()

    def close(self):
        self.sock.close()


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeModelServer()
        self.addCleanup(self.fake.close)

    def test_openai_compatible_request_and_usage(self):
        model = ModelConfig(provider="openai", name="m1", base_url=self.fake.url + "/v1", max_output_tokens=50)
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "sk-test"}):
            out = OpenAIProvider(model).complete(ENDPOINT, "sys", "user", {})
        self.assertEqual((out.text, out.tokens_in, out.tokens_out), ("hola", 12, 3))
        path, headers, body = self.fake.requests[0]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(headers["Authorization"], "Bearer sk-test")
        self.assertEqual(body["messages"][0], {"role": "system", "content": "sys"})
        self.assertEqual(body["max_tokens"], 50)
        self.assertNotIn("response_format", body)

    def test_json_endpoints_ask_for_json(self):
        model = ModelConfig(provider="ollama", name="llama3.2", base_url=self.fake.url + "/v1")
        OllamaProvider(model).complete(Endpoint(name="j", template="x", output="json"), "", "u", {})
        _, headers, body = self.fake.requests[0]
        self.assertEqual(body["response_format"], {"type": "json_object"})
        self.assertNotIn("Authorization", headers)
        self.assertEqual(len(body["messages"]), 1)

    def test_anthropic_request_and_usage(self):
        model = ModelConfig(provider="anthropic", name="claude-x", base_url=self.fake.url)
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "ak-test"}):
            out = AnthropicProvider(model).complete(ENDPOINT, "sys", "user", {})
        self.assertEqual((out.text, out.tokens_in, out.tokens_out), ("hello", 20, 4))
        path, headers, body = self.fake.requests[0]
        self.assertEqual(path, "/v1/messages")
        self.assertEqual(headers["X-Api-Key"], "ak-test")
        self.assertEqual(body["system"], "sys")

    def test_missing_key_names_the_variable(self):
        model = ModelConfig(provider="openai", name="m", api_key_env="MY_KEY", base_url=self.fake.url)
        with mock.patch.dict(os.environ, {}, clear=True), self.assertRaises(ProviderError) as ctx:
            OpenAIProvider(model).complete(ENDPOINT, "", "u", {})
        self.assertIn("MY_KEY", str(ctx.exception))
        self.assertEqual(self.fake.requests, [])

    def test_http_errors_become_provider_errors(self):
        bad = FakeModelServer(status=429)
        self.addCleanup(bad.close)
        model = ModelConfig(provider="ollama", name="m", base_url=bad.url)
        with self.assertRaises(ProviderError) as ctx:
            OllamaProvider(model).complete(ENDPOINT, "", "u", {})
        self.assertIn("HTTP 429", str(ctx.exception))

    def test_unreachable_server(self):
        model = ModelConfig(provider="ollama", name="m", base_url="http://127.0.0.1:9", timeout_seconds=2)
        with self.assertRaises(ProviderError) as ctx:
            OllamaProvider(model).complete(ENDPOINT, "", "u", {})
        self.assertIn("could not reach", str(ctx.exception))

    def test_dropped_connection(self):
        closing = ClosingServer()
        self.addCleanup(closing.close)
        model = ModelConfig(provider="ollama", name="m", base_url=closing.url, timeout_seconds=5)
        with self.assertRaises(ProviderError) as ctx:
            OllamaProvider(model).complete(ENDPOINT, "", "u", {})
        self.assertIn("connection to the model provider was lost", str(ctx.exception))

    def test_mock_is_deterministic_and_free(self):
        a = MockProvider().complete(ENDPOINT, "s", "u", {"x": 1})
        b = MockProvider().complete(ENDPOINT, "s", "u", {"x": 1})
        self.assertEqual(a.text, b.text)
        self.assertIn("x=1", a.text)
        self.assertIsInstance(make_provider(ModelConfig()), MockProvider)


if __name__ == "__main__":
    unittest.main()
