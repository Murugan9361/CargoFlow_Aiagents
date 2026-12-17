"""Creates infra/.env from infra/.env.example, filling secrets with random values.
Refuses to overwrite an existing infra/.env."""
import re
import secrets
import sys
from pathlib import Path

infra = Path(__file__).resolve().parents[1] / "infra"
target = infra / ".env"
if target.exists():
    sys.exit(f"{target} already exists; not touching it.")

text = (infra / ".env.example").read_text(encoding="utf-8")
pattern = re.compile(r"^(MYSQL_ROOT_PASSWORD|CF_[A-Z]+_DB_PASSWORD|ADMIN_PASSWORD|JWT_SECRET)=$", re.M)
target.write_text(
    pattern.sub(lambda m: f"{m[1]}={secrets.token_urlsafe(32)}", text), encoding="utf-8", newline="\n"
)
print(f"Created {target}")
print("Your gateway login is ADMIN_EMAIL / ADMIN_PASSWORD in that file.")
