"""No OpenAI key may sit in a tracked file. Needs git, so it runs on the host (not in the test container)."""
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
KEY = re.compile(r"\bsk-(proj-|svcacct-|admin-)?[A-Za-z0-9_-]{24,}")
SET = re.compile(r"^[ \t]*OPENAI_API_KEY[ \t]*[:=][ \t]*(?!your-key-here|\$\{)[^\s#]+", re.MULTILINE)
FAKE = re.compile(r"test|fake|sha|dummy|example|placeholder|xxx", re.IGNORECASE)  # fixtures in other tests


def tracked():
    out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    for name in out.splitlines():
        path = ROOT / name
        if path.suffix.lower() in {".jpg", ".png", ".ico", ".woff", ".woff2", ".pdf"} or not path.is_file():
            continue
        yield name, path.read_text(encoding="utf-8", errors="ignore")


def test_no_secrets_no_openai_key_in_tracked_files():
    leaks = [n for n, text in tracked() if any(not FAKE.search(m.group()) for m in KEY.finditer(text))]
    assert leaks == []


def test_no_secrets_the_env_files_hold_no_filled_in_key():
    leaks = [n for n, text in tracked() if n.endswith((".env", ".env.example")) and SET.search(text)]
    assert leaks == []
