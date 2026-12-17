"""Runs every test suite, each in its own pytest process (services must not share imports).

  py -3.12 scripts/test.py          creates .venv on first run, then runs everything
MySQL and Redis must be up: cd infra; docker compose up -d mysql redis
(the migration test also needs the services to have started once).
"""
import os
import subprocess
import sys
import venv
from pathlib import Path

root = Path(__file__).resolve().parents[1]
venv_dir = root / ".venv"
python = venv_dir / ("Scripts/python.exe" if os.name == "nt" else "bin/python")

if sys.version_info[:2] != (3, 12):
    sys.exit("Run this with Python 3.12:  py -3.12 scripts/test.py")

if not (venv_dir / ".ready").exists():
    venv.create(venv_dir, with_pip=True)
    subprocess.check_call([python, "-m", "pip", "install", "-q", "-r", root / "requirements-dev.txt"])
    subprocess.check_call([python, "-m", "pip", "install", "-q", "--no-deps", "-e", root / "shared"])
    (venv_dir / ".ready").touch()

env = os.environ.copy()
env_file = root / "infra" / ".env"
if not env_file.exists():
    sys.exit("infra/.env is missing. Run:  py -3.12 scripts/make_env.py")
for line in env_file.read_text(encoding="utf-8").splitlines():
    if line and not line.startswith("#") and "=" in line:
        key, value = line.split("=", 1)
        if key.startswith("CF_") or key in ("MYSQL_HOST_PORT", "REDIS_HOST_PORT"):
            env[key] = value
env["TEST_REDIS_URL"] = f"redis://127.0.0.1:{env.get('REDIS_HOST_PORT', '6380')}/15"

suites = [root / "shared", root / "gateway", *sorted((root / "services").iterdir()), root / "infra" / "tests"]
failed = []
for suite in suites:
    name = suite.relative_to(root).as_posix()
    print(f"\n===== {name}", flush=True)
    cmd = [python, "-m", "pytest", "-q", "--tb=short", "-p", "no:cacheprovider", "-o", "asyncio_mode=auto", "-o", "asyncio_default_fixture_loop_scope=function", "-W", "ignore::DeprecationWarning:starlette.testclient", *sys.argv[1:]]
    if subprocess.call(cmd, cwd=suite, env=env) != 0:
        failed.append(name)

print("\nFAILED: " + ", ".join(failed) if failed else f"\nALL {len(suites)} SUITES PASSED")
sys.exit(1 if failed else 0)
