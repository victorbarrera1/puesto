import unittest

from puesto.config import ConfigError, load
from puesto.scaffold import example_files, write_files

from .helpers import Project


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.project = Project()

    def tearDown(self):
        self.project.cleanup()

    def test_loads_endpoints_plans_and_defaults(self):
        config = self.project.config()
        self.assertEqual(config.name, "Test API")
        self.assertEqual(list(config.endpoints), ["echo", "data", "script"])
        self.assertEqual(config.endpoints["script"].kind, "script")
        self.assertEqual(config.endpoints["echo"].inputs["tone"].default, "fun")
        self.assertEqual(config.plans["pro"].per_minute, 2)
        self.assertEqual(config.db_path(), (self.project.dir / "puesto.db").resolve())

    def test_example_project_is_valid(self):
        write_files(self.project.dir, example_files(), force=True)
        config = load(self.project.path)
        self.assertIn("describe", config.endpoints)
        self.assertIn("Never reveal", config.endpoints["describe"].system)

    def check_error(self, old: str, new: str, expected: str):
        text = self.project.path.read_text(encoding="utf-8").replace(old, new, 1)
        self.project.path.write_text(text, encoding="utf-8")
        with self.assertRaises(ConfigError) as ctx:
            load(self.project.path)
        self.assertIn(expected, str(ctx.exception))

    def test_unknown_placeholder(self):
        self.check_error("{{tone}} tone", "{{mood}} tone", "no input named 'mood'")

    def test_endpoint_name_must_fit_url(self):
        self.check_error('name = "echo"', 'name = "Echo Endpoint"', "becomes the URL")

    def test_usage_is_reserved(self):
        self.check_error('name = "echo"', 'name = "usage"', "reserved")

    def test_handler_and_template_together(self):
        self.check_error('handler = "tools.py:double"', 'handler = "tools.py:double"\ntemplate = "x"',
                         "not both")

    def test_bad_provider(self):
        self.check_error('provider = "mock"', 'provider = "gpt"', "provider must be one of")

    def test_real_provider_needs_model_name(self):
        self.check_error('provider = "mock"', 'provider = "openai"', "needs a model name")

    def test_plan_needs_monthly_requests(self):
        self.check_error("monthly_requests = 3", "monthly_requests = -1", "whole number")

    def test_missing_file_mentions_init(self):
        with self.assertRaises(ConfigError) as ctx:
            load(self.project.dir / "nope.toml")
        self.assertIn("puesto init", str(ctx.exception))

    def test_invalid_toml(self):
        self.project.path.write_text("[service\nname=1", encoding="utf-8")
        with self.assertRaises(ConfigError) as ctx:
            load(self.project.path)
        self.assertIn("not valid TOML", str(ctx.exception))

    def test_missing_template_file(self):
        self.check_error('template = "Describe {{product}} in a {{tone}} tone."', 'template_file = "missing.md"',
                         "cannot read")


if __name__ == "__main__":
    unittest.main()
