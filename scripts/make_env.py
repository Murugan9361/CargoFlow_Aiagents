"""Creates infra/.env from infra/.env.example, filling secrets with random values.
Refuses to overwrite an existing infra/.env."""
import re
import secrets
import sys
from pathlib import Path

from cryptography.fernet import Fernet

infra = Path(__file__).resolve().parents[1] / "infra"
target = infra / ".env"
if target.exists():
    # Never overwrite it, but add the master encryption key if an older file lacks one.
    existing = target.read_text(encoding="utf-8")
    if not re.search(r"^CARGOFLOW_MASTER_KEY=\S", existing, re.M):
        existing = re.sub(r"^CARGOFLOW_MASTER_KEY=.*\n?", "", existing, flags=re.M)
        addition = f"\n# Encrypts agent API keys at rest. Keep it secret; losing it makes stored keys unreadable.\nCARGOFLOW_MASTER_KEY={Fernet.generate_key().decode()}\n"
        target.write_text(existing.rstrip("\n") + "\n" + addition, encoding="utf-8", newline="\n")
        sys.exit(f"{target} already existed; added CARGOFLOW_MASTER_KEY and changed nothing else.")
    sys.exit(f"{target} already exists; not touching it.")

text = (infra / ".env.example").read_text(encoding="utf-8")
pattern = re.compile(r"^(MYSQL_ROOT_PASSWORD|CF_[A-Z]+_DB_PASSWORD|ADMIN_PASSWORD|JWT_SECRET)=$", re.M)
filled = pattern.sub(lambda m: f"{m[1]}={secrets.token_urlsafe(32)}", text)
filled = re.sub(r"^CARGOFLOW_MASTER_KEY=$", lambda m: f"CARGOFLOW_MASTER_KEY={Fernet.generate_key().decode()}", filled, flags=re.M)
target.write_text(filled, encoding="utf-8", newline="\n")
print(f"Created {target}")
print("Your gateway login is ADMIN_EMAIL / ADMIN_PASSWORD in that file.")
