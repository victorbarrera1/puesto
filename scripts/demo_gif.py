"""Record docs/demo.gif from real puesto commands.

Usage:  uv run --with pillow python scripts/demo_gif.py

Every command really runs (the API server included) in a temporary folder,
and its real output is drawn into an animated terminal.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
PORT = 8000
STEPS = [
    "puesto init shop",
    "cd shop",
    'export KEY=$(puesto keys create --name "Acme Shop" --plan free)',
    "puesto serve &",
    'curl -s localhost:8000/v1/describe -H "Authorization: Bearer $KEY" \\\n'
    "    -d '{\"product\": \"Ceramic mug\", \"tone\": \"premium\"}' | jq",
    'for i in 1 2 3 4 5; do curl -s -o /dev/null -w "%{http_code} " \\\n'
    '    localhost:8000/v1/seo-check -H "Authorization: Bearer $KEY" -d \'{"title": "Mug"}\'; done',
    'curl -s localhost:8000/v1/seo-check -H "Authorization: Bearer $KEY" \\\n'
    "    -d '{\"title\": \"Mug\"}' | jq .error.message",
    "puesto usage",
]

WIDTH, HEIGHT = 1100, 580
MARGIN, LINE, SIZE = 22, 23, 16
ROWS = (HEIGHT - 2 * MARGIN - 28) // LINE
BG, FG, PROMPT, DIM, BAR = (22, 24, 30), (228, 230, 236), (110, 207, 151), (140, 146, 160), (40, 43, 52)
FONTS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/Library/Fonts/Menlo.ttc",
    "C:/Windows/Fonts/consola.ttf",
]


def font() -> ImageFont.FreeTypeFont:
    for path in FONTS:
        if Path(path).exists():
            return ImageFont.truetype(path, SIZE)
    return ImageFont.load_default()


def run_all(workdir: Path) -> list[tuple[str, list[str]]]:
    """Run every step in one bash session and split the output per step."""
    marker = "__PUESTO_STEP__"
    script = ["set +e", f"export PATH={Path(sys.executable).parent}:$PATH"]
    for step in STEPS:
        if step == "puesto serve &":
            script.append(f"puesto serve --port {PORT} 2>serve.log & sleep 1; head -1 serve.log")
        else:
            script.append(step + " 2>&1")
        script.append(f"echo {marker}")
    script.append("kill %1 2>/dev/null; wait 2>/dev/null")
    env = {**os.environ, "PUESTO_DB": str(workdir / "demo.db"), "PYTHONUTF8": "1"}
    out = subprocess.run(["bash", "-c", "\n".join(script)], cwd=workdir, env=env,
                         capture_output=True, text=True, timeout=60).stdout
    chunks = out.split(marker + "\n")
    result = []
    for step, chunk in zip(STEPS, chunks, strict=False):
        lines = chunk.rstrip("\n").splitlines()
        if step.startswith("export KEY"):
            lines = [line for line in lines if not line.startswith("pk_")]
        result.append((step, lines))
    return result


def color(line: str):
    if line.startswith("$ ") or line.startswith("  "):
        return PROMPT if line.startswith("$ ") else FG
    if "429" in line or "Try again" in line:
        return (240, 150, 110)
    return FG


def frame(lines: list[str], fnt, cursor: bool) -> Image.Image:
    img = Image.new("RGB", (WIDTH, HEIGHT), BG)
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, WIDTH, 28], fill=BAR)
    for i, c in enumerate([(237, 106, 94), (245, 191, 79), (98, 197, 84)]):
        draw.ellipse([14 + i * 20, 9, 26 + i * 20, 21], fill=c)
    draw.text((WIDTH // 2 - 160, 6), "puesto: sell your AI prompt as an API", fill=DIM, font=fnt)
    shown = lines[-ROWS:]
    y = 28 + MARGIN
    for line in shown:
        if line.startswith("$ "):
            draw.text((MARGIN, y), "$", fill=PROMPT, font=fnt)
            draw.text((MARGIN + 18, y), line[2:], fill=FG, font=fnt)
        else:
            draw.text((MARGIN, y), line, fill=color(line) if not line.startswith("  ") else FG, font=fnt)
        y += LINE
    if cursor:
        last = shown[-1] if shown else ""
        x = MARGIN + int(fnt.getlength(last)) + 2
        draw.rectangle([x, y - LINE + 3, x + 9, y - 3], fill=FG)
    return img


def wrap(line: str, width: int = 100) -> list[str]:
    indent = len(line) - len(line.lstrip())
    return textwrap.wrap(line, width, subsequent_indent=" " * (indent + 2), drop_whitespace=False) or [line]


def main() -> int:
    if not shutil.which("jq"):
        print("jq is needed for the demo", file=sys.stderr)
        return 1
    fnt = font()
    with tempfile.TemporaryDirectory() as tmp:
        workdir = Path(tmp)
        results = run_all(workdir)
    frames, durations, screen = [], [], []
    for step, output in results:
        cmd_lines = step.split("\n")
        for n, cmd in enumerate(cmd_lines):
            prefix = "$ " if n == 0 else "  "
            screen.append(prefix)
            for i in range(0, len(cmd) + 1, 6):
                screen[-1] = prefix + cmd[:i]
                frames.append(frame(screen, fnt, True))
                durations.append(35)
            screen[-1] = prefix + cmd
        frames.append(frame(screen, fnt, True))
        durations.append(350)
        for line in output:
            screen.extend(wrap(line))
        frames.append(frame(screen, fnt, False))
        durations.append(1900 if output else 500)
    durations[-1] = 4500
    target = ROOT / "docs" / "demo.gif"
    frames[0].save(target, save_all=True, append_images=frames[1:], duration=durations, loop=0, optimize=True)
    print(f"wrote {target} ({target.stat().st_size // 1024} KB, {len(frames)} frames)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
