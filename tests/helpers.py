import tempfile
import textwrap
from pathlib import Path

from puesto.config import load

BASIC = """
[service]
name = "Test API"
description = "For tests."

[model]
provider = "mock"

[limits]
monthly_token_budget = {budget}

[[endpoints]]
name = "echo"
system = "You are a careful assistant that writes short product descriptions for small online shops only."
template = "Describe {{{{product}}}} in a {{{{tone}}}} tone."
[endpoints.inputs.product]
type = "string"
required = true
max_length = 50
[endpoints.inputs.tone]
type = "string"
enum = ["fun", "formal"]
default = "fun"

[[endpoints]]
name = "data"
template = "Return JSON for {{{{n}}}}"
output = "json"
[endpoints.inputs.n]
type = "integer"
min = 1
max = 10
required = true

[[endpoints]]
name = "script"
handler = "tools.py:double"
[endpoints.inputs.x]
type = "number"
required = true

[[plans]]
name = "free"
monthly_requests = 3
per_minute = 0
price = "Free"

[[plans]]
name = "pro"
monthly_requests = 100
per_minute = 2
price = "US$9"
"""

TOOLS = """
def double(x):
    if x < 0:
        raise ValueError("secret detail")
    return {"result": x * 2}
"""


class Project:
    """A temporary folder with a puesto.toml."""

    def __init__(self, toml: str | None = None, budget: int = 0):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.dir = Path(self.tmp.name)
        text = toml if toml is not None else BASIC.format(budget=budget)
        (self.dir / "puesto.toml").write_text(textwrap.dedent(text), encoding="utf-8")
        (self.dir / "tools.py").write_text(TOOLS, encoding="utf-8")

    @property
    def path(self) -> Path:
        return self.dir / "puesto.toml"

    def config(self):
        return load(self.path)

    def cleanup(self):
        self.tmp.cleanup()
