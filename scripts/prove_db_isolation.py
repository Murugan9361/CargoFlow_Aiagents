"""Logs in as each of the 11 MySQL users and tries to read each of the 11 databases.

  py -3.12 scripts/prove_db_isolation.py     (needs the mysql container running)
Exit code 0 only if every user can read its own database and is denied the other 10.
"""
import subprocess
import sys
from pathlib import Path

DBS = ["core", "research", "ads", "outreach", "whatsapp", "calling",
       "qualifier", "handoff", "nurture", "closing", "analytics"]

script = r'''
for u in %s; do
  var="CF_${u^^}_DB_PASSWORD"
  for d in %s; do
    out=$(MYSQL_PWD="${!var}" mysql -h 127.0.0.1 -u"cf_$u" -N -e "SELECT COUNT(*) FROM cargoflow_$d.alembic_version" 2>&1)
    if [ $? -eq 0 ]; then r=OK
    elif echo "$out" | grep -qE "ERROR (1044|1142)"; then r=denied
    else r="error:$out"; fi
    echo "$u|$d|$r"
  done
done
''' % (" ".join(DBS), " ".join(DBS))

infra = Path(__file__).resolve().parents[1] / "infra"
out = subprocess.run(["docker", "compose", "exec", "-T", "mysql", "bash", "-c", script],
                     cwd=infra, capture_output=True, text=True, check=True).stdout
results = {(u, d): r for u, d, r in (line.split("|", 2) for line in out.strip().splitlines())}

short = [d[:5] for d in DBS]
print("rows = MySQL user, columns = database (cargoflow_*)\n")
print(f"{'':<14}" + "".join(f"{s:<7}" for s in short))
bad = []
for u in DBS:
    cells = []
    for d in DBS:
        r = results.get((u, d), "missing")
        expected = "OK" if u == d else "denied"
        if r != expected:
            bad.append(f"cf_{u} -> cargoflow_{d}: expected {expected}, got {r}")
        cells.append("OK" if r == "OK" else "." if r == "denied" else "??")
    print(f"{'cf_' + u:<14}" + "".join(f"{c:<7}" for c in cells))

print("\nOK = can read    . = access denied by MySQL")
if bad:
    print("\nFAIL\n" + "\n".join(bad))
    sys.exit(1)
print("\nPASS: 11 users can read their own database, all 110 cross-database reads denied")
