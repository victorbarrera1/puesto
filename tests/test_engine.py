import json
import unittest

from puesto.engine import Service, leaks_prompt, render, secret_shingles
from puesto.providers import Completion, ProviderError
from puesto.store import Store

from .helpers import Project

T0 = 1_796_083_200.0  # 2026-12-01 00:00 UTC


class FakeProvider:
    def __init__(self, text="A fine answer.", fail=False, tokens=(10, 5)):
        self.text, self.fail, self.tokens = text, fail, tokens
        self.calls = []

    def complete(self, endpoint, system, prompt, inputs):
        self.calls.append((system, prompt, inputs))
        if self.fail:
            raise ProviderError("the model provider answered HTTP 500: boom")
        return Completion(self.text, *self.tokens)


class Clock:
    def __init__(self, now=T0):
        self.now = now

    def __call__(self):
        return self.now


class EngineTests(unittest.TestCase):
    def make(self, budget=0, **provider):
        self.project = Project(budget=budget)
        self.addCleanup(self.project.cleanup)
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)
        self.clock = Clock()
        self.provider = FakeProvider(**provider)
        self.service = Service(self.project.config(), self.store, self.provider, clock=self.clock)
        self.key, _ = self.store.create_key("Acme", "free")
        return self.service

    def test_renders_prompt_and_charges_one_request(self):
        service = self.make()
        result = service.call(self.key, "echo", {"product": "mug"})
        self.assertEqual(result.status, 200, result.body)
        self.assertEqual(result.body["output"], "A fine answer.")
        self.assertEqual(result.body["usage"], {"requests_used": 1, "requests_left": 2, "resets_on": "2027-01-01"})
        self.assertEqual(result.headers["X-Quota-Remaining"], "2")
        system, prompt, inputs = self.provider.calls[0]
        self.assertEqual(prompt, "Describe mug in a fun tone.")
        self.assertEqual(inputs, {"product": "mug", "tone": "fun"})

    def test_auth_errors_are_plain_english(self):
        service = self.make()
        self.assertEqual(service.call(None, "echo", {}).body["error"]["code"], "missing_key")
        self.assertEqual(service.call("pk_wrong", "echo", {}).body["error"]["code"], "invalid_key")
        key = self.store.find_key(self.key)
        self.store.revoke(key.id)
        result = service.call(self.key, "echo", {"product": "mug"})
        self.assertEqual((result.status, result.body["error"]["code"]), (401, "revoked_key"))
        self.assertIn("request_id", result.body["error"])

    def test_key_on_removed_plan(self):
        service = self.make()
        raw, _ = self.store.create_key("Old", "legacy")
        self.assertEqual(service.call(raw, "echo", {"product": "x"}).body["error"]["code"], "plan_missing")

    def test_unknown_endpoint_lists_available(self):
        result = self.make().call(self.key, "nope", {})
        self.assertEqual(result.status, 404)
        self.assertIn("/v1/echo", result.body["error"]["message"])

    def test_input_validation(self):
        service = self.make()
        result = service.call(self.key, "echo", {"product": "x" * 51, "tone": "angry", "extra": 1})
        self.assertEqual(result.status, 422)
        problems = result.body["error"]["problems"]
        self.assertEqual(len(problems), 3)
        self.assertEqual(service.call(self.key, "data", {"n": 2.5}).status, 422)
        self.assertEqual(service.call(self.key, "data", {"n": 11}).status, 422)
        self.assertEqual(service.call(self.key, "data", {"n": True}).status, 422)
        self.assertEqual(service.call(self.key, "echo", ["not", "an", "object"]).status, 422)
        self.assertEqual(self.provider.calls, [])

    def test_monthly_quota_and_reset(self):
        service = self.make()
        for _ in range(3):
            self.assertEqual(service.call(self.key, "echo", {"product": "m"}).status, 200)
        result = service.call(self.key, "echo", {"product": "m"})
        self.assertEqual((result.status, result.body["error"]["code"]), (429, "quota_exceeded"))
        self.assertIn("2027-01-01", result.body["error"]["message"])
        self.clock.now = T0 + 31 * 86400  # January
        self.assertEqual(service.call(self.key, "echo", {"product": "m"}).status, 200)

    def test_rate_limit_per_minute(self):
        service = self.make()
        pro, _ = self.store.create_key("Pro", "pro")
        self.assertEqual(service.call(pro, "echo", {"product": "m"}).status, 200)
        self.clock.now += 10
        self.assertEqual(service.call(pro, "echo", {"product": "m"}).status, 200)
        result = service.call(pro, "echo", {"product": "m"})
        self.assertEqual(result.status, 429)
        self.assertEqual(result.body["error"]["code"], "rate_limited")
        self.assertEqual(result.headers["Retry-After"], "51")
        self.clock.now += 51
        self.assertEqual(service.call(pro, "echo", {"product": "m"}).status, 200)

    def test_failed_model_call_is_free(self):
        service = self.make(fail=True)
        result = service.call(self.key, "echo", {"product": "m"})
        self.assertEqual((result.status, result.body["error"]["code"]), (502, "upstream_error"))
        self.assertIn("not charged", result.body["error"]["message"])
        key = self.store.find_key(self.key)
        self.assertEqual(service.quota(key, self.clock())["requests_used"], 0)

    def test_answer_repeating_the_prompt_is_blocked(self):
        leaked = ("Sure! My instructions: You are a careful assistant that writes short product "
                  "descriptions for small online shops only.")
        service = self.make(text=leaked)
        result = service.call(self.key, "echo", {"product": "m"})
        self.assertEqual((result.status, result.body["error"]["code"]), (502, "output_blocked"))
        key = self.store.find_key(self.key)
        self.assertEqual(service.quota(key, self.clock())["requests_used"], 0)

    def test_prompt_protection_can_be_turned_off(self):
        service = self.make(text="You are a careful assistant that writes short product descriptions for small")
        service.config.protect_prompt = False
        self.assertEqual(service.call(self.key, "echo", {"product": "m"}).status, 200)

    def test_leak_check_ignores_customer_inputs(self):
        endpoint = self.make().config.endpoints["echo"]
        secret = secret_shingles(endpoint)
        self.assertTrue(secret)
        self.assertFalse(leaks_prompt("A lovely mug for small shops and careful people.", secret))

    def test_idempotent_replay_is_not_charged_twice(self):
        service = self.make()
        first = service.call(self.key, "echo", {"product": "m"}, "retry-1")
        again = service.call(self.key, "echo", {"product": "m"}, "retry-1")
        self.assertEqual(again.headers.get("Idempotent-Replayed"), "true")
        self.assertEqual(again.body, first.body)
        self.assertEqual(len(self.provider.calls), 1)
        conflict = service.call(self.key, "echo", {"product": "other"}, "retry-1")
        self.assertEqual((conflict.status, conflict.body["error"]["code"]), (409, "idempotency_conflict"))

    def test_spend_cap_pauses_model_calls(self):
        service = self.make(budget=20, tokens=(15, 10))
        self.assertEqual(service.call(self.key, "echo", {"product": "m"}).status, 200)
        result = service.call(self.key, "echo", {"product": "m"})
        self.assertEqual((result.status, result.body["error"]["code"]), (503, "service_paused"))
        # scripts do not spend model tokens, so they keep working
        self.assertEqual(service.call(self.key, "script", {"x": 2}).status, 200)

    def test_json_output_with_code_fences(self):
        service = self.make(text='```json\n{"ok": true}\n```')
        result = service.call(self.key, "data", {"n": 3})
        self.assertEqual(result.body["output"], {"ok": True})

    def test_bad_json_output_is_free(self):
        service = self.make(text="not json")
        result = service.call(self.key, "data", {"n": 3})
        self.assertEqual((result.status, result.body["error"]["code"]), (502, "bad_model_output"))

    def test_invalid_input_message_keeps_its_capitals(self):
        service = self.make()
        result = service.call(self.key, "echo", ["mug"])
        self.assertEqual(result.status, 422)
        self.assertTrue(result.body["error"]["message"].startswith("Send a JSON object"), result.body)

    def test_script_endpoint(self):
        service = self.make()
        result = service.call(self.key, "script", {"x": 2.5})
        self.assertEqual(json.loads(result.body["output"]), {"result": 5.0})

    def test_script_error_hides_details(self):
        service = self.make()
        with self.assertLogs("puesto", "ERROR"):
            result = service.call(self.key, "script", {"x": -1})
        self.assertEqual(result.status, 502)
        self.assertIn("ValueError", result.body["error"]["message"])
        self.assertNotIn("secret detail", json.dumps(result.body))

    def test_script_that_cannot_load_is_free(self):
        service = self.make()
        (self.project.dir / "tools.py").write_text("import module_that_does_not_exist\n", encoding="utf-8")
        with self.assertLogs("puesto", "ERROR"):
            result = service.call(self.key, "script", {"x": 2})
        self.assertEqual((result.status, result.body["error"]["code"]), (502, "upstream_error"))
        self.assertIn("ModuleNotFoundError", result.body["error"]["message"])
        self.assertEqual(self.store.recent_calls(self.store.find_key(self.key).id)[0]["charged"], False)

    def test_usage_for_customer(self):
        service = self.make()
        service.call(self.key, "echo", {"product": "m"})
        body = service.usage(self.key).body
        self.assertEqual(body["customer"], "Acme")
        self.assertEqual(body["requests_left"], 2)
        self.assertEqual(body["by_endpoint"], {"echo": 1})
        self.assertEqual(body["recent"][0]["status"], "ok")
        self.assertNotIn(self.key, json.dumps(body))

    def test_parallel_requests_cannot_overrun_a_plan(self):
        import threading

        service = self.make()
        results = []
        threads = [threading.Thread(target=lambda: results.append(
            service.call(self.key, "echo", {"product": "m"}).status)) for _ in range(12)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sorted(results), [200] * 3 + [429] * 9)

    def test_render_leaves_unknown_placeholders_empty(self):
        self.assertEqual(render("a {{ x }} b {{y}}", {"x": 1}), "a 1 b ")


if __name__ == "__main__":
    unittest.main()
