import contextlib
import io
import os
import unittest
from unittest import mock

from puesto.cli import main

from .helpers import Project


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


class CliTests(unittest.TestCase):
    def setUp(self):
        self.project = Project()
        self.addCleanup(self.project.cleanup)
        self.cfg = str(self.project.path)
        patcher = mock.patch.dict(os.environ, {"PUESTO_DB": str(self.project.dir / "cli.db")})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_init_creates_a_working_project(self):
        target = self.project.dir / "shop"
        code, out, _ = run("init", str(target))
        self.assertEqual(code, 0)
        for name in ("puesto.toml", "prompts/describe.system.md", "tools.py", ".gitignore"):
            self.assertTrue((target / name).is_file(), name)
        code, _, err = run("init", str(target))
        self.assertEqual(code, 1)
        self.assertIn("--force", err)
        code, out, _ = run("-c", str(target / "puesto.toml"), "try", "seo-check", "title=Mug")
        self.assertEqual(code, 0)
        self.assertIn('"ok": true', out)

    def test_check(self):
        code, out, _ = run("-c", self.cfg, "check")
        self.assertEqual(code, 0)
        self.assertIn("POST /v1/echo", out)
        self.assertIn("plan pro", out)

    def test_check_reports_config_errors(self):
        code, _, err = run("-c", str(self.project.dir / "missing.toml"), "check")
        self.assertEqual(code, 1)
        self.assertIn("puesto init", err)

    def test_check_explains_a_script_that_cannot_load(self):
        (self.project.dir / "tools.py").write_text("import module_that_does_not_exist\n", encoding="utf-8")
        code, _, err = run("-c", self.cfg, "check")
        self.assertEqual(code, 1)
        self.assertIn("could not be loaded", err)
        self.assertIn("module_that_does_not_exist", err)

    def test_try_parses_typed_inputs(self):
        code, out, err = run("-c", self.cfg, "try", "script", "x=21")
        self.assertEqual(code, 0, err)
        self.assertIn("42", out)
        code, _, err = run("-c", self.cfg, "try", "echo", "tone=angry")
        self.assertEqual(code, 1)
        self.assertIn("product is required", err)

    def test_keys_lifecycle_and_usage(self):
        code, out, err = run("-c", self.cfg, "keys", "create", "--name", "Acme", "--plan", "pro", "--email", "a@b.c")
        self.assertEqual(code, 0)
        raw = out.strip()
        self.assertTrue(raw.startswith("pk_"))
        self.assertIn("cannot be shown again", err)
        code, out, _ = run("-c", self.cfg, "keys", "list")
        self.assertIn("Acme", out)
        self.assertNotIn(raw, out)
        prefix = raw[:10]
        self.assertEqual(run("-c", self.cfg, "keys", "plan", prefix, "free")[0], 0)
        code, out, _ = run("-c", self.cfg, "keys", "revoke", prefix)
        self.assertIn("Revoked", out)
        code, out, _ = run("-c", self.cfg, "usage", "--csv")
        self.assertTrue(out.startswith("month,key,customer"))
        self.assertIn("Acme,a@b.c,free,Free", out)
        self.assertEqual(run("-c", self.cfg, "keys", "create", "--name", "X", "--plan", "gold")[0], 1)
        with self.assertRaises(SystemExit):
            run("-c", self.cfg, "keys", "revoke", "pk_none")

    def test_export_docker(self):
        target = self.project.dir / "deploy"
        target.mkdir()
        code, out, _ = run("export", "docker", str(target))
        self.assertEqual(code, 0)
        dockerfile = (target / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn('CMD ["puesto", "serve"]', dockerfile)
        self.assertIn("PUESTO_DB=/data/puesto.db", dockerfile)
        self.assertIn("puesto.db", (target / ".dockerignore").read_text(encoding="utf-8"))

    def test_version(self):
        with self.assertRaises(SystemExit) as ctx, contextlib.redirect_stdout(io.StringIO()) as out:
            main(["--version"])
        self.assertEqual(ctx.exception.code, 0)
        self.assertIn("puesto 0.", out.getvalue())


if __name__ == "__main__":
    unittest.main()
