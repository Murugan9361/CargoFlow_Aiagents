"""Saves the free OpenRouter API key into infra/.env.

Typing is hidden, nothing is printed, and no other line in the file is touched.
Press Enter at a prompt to leave that key as it is.
"""
import os
import sys
from getpass import getpass
from pathlib import Path

KEYS = (("OPENROUTER_API_KEY", "OpenRouter API key"),)
path = Path(__file__).resolve().parents[1] / "infra" / ".env"
if not path.exists():
    sys.exit(f"{path} does not exist.")

lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
print("Paste the key and press Enter. Nothing will appear while you paste. That is normal.\n")
saved = []
for name, label in KEYS:
    matches = [i for i, line in enumerate(lines) if line.startswith(name + "=")]
    if len(matches) != 1:
        sys.exit(f"Expected one {name}= line in {path}, found {len(matches)}. Nothing was saved.")
    value = getpass(f"{label}: ").strip()
    if not value:
        print("  skipped, left as it was")
        continue
    if not value.isascii() or any(c.isspace() or c in "\"'#$`\\" for c in value):
        sys.exit("That does not look like an API key (it has spaces or unusual characters). Nothing was saved.")
    lines[matches[0]] = f"{name}={value}\n"
    saved.append(label)
    print(f"  received ({len(value)} characters)")

if saved:
    temporary = path.with_name(".env.new")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
        f.write("".join(lines))
    os.replace(temporary, path)
    print("\nSaved: " + ", ".join(saved))
else:
    print("\nNothing to save.")
