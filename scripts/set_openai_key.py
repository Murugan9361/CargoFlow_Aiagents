"""Puts your OpenAI key into infra/.env without showing it. Run: python3 scripts/set_openai_key.py"""

import getpass
from pathlib import Path

ENV = Path(__file__).resolve().parents[1] / "infra" / ".env"

key = getpass.getpass("Paste the OpenAI key (it stays hidden), then press Enter: ").strip()
if not key.startswith("sk-") or any(c.isspace() for c in key):
    raise SystemExit("That does not look like an OpenAI key. Nothing was changed.")
lines = [line for line in ENV.read_text().splitlines() if not line.startswith("OPENAI_API_KEY=")]
ENV.write_text("\n".join([*lines, f"OPENAI_API_KEY={key}"]) + "\n")
print("Saved to infra/.env. It is used only when OPENAI_ENABLED=true there (each message is billed).")
print("Then restart the research agent:")
print("  docker compose -f infra/docker-compose.yml up -d --no-deps research-agent")
