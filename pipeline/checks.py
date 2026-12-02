"""Quality checks run after every data build.

If any check fails, this script exits with an error, the nightly job stops,
and yesterday's site stays online. Run:  python pipeline/checks.py
"""

import json
import sqlite3
import sys

DB = "data/ledger.sqlite"
BASELINE = "pipeline/baseline_counts.json"   # seat counts from the last good build
MAX_CHANGE = 0.10                              # alert if a state's count moves >10%

failures, warnings = [], []
con = sqlite3.connect(DB)
q = lambda sql, *a: con.execute(sql, a).fetchall()

# 1. Every legislator has the basics.
for col in ("name", "party", "chamber", "district", "slug"):
    n = q(f"SELECT COUNT(*) FROM legislators WHERE {col} IS NULL OR TRIM({col}) = ''")[0][0]
    if n:
        failures.append(f"{n} legislators missing {col}")

# 2. No duplicate page addresses.
dupes = q("SELECT state, slug, COUNT(*) FROM legislators GROUP BY state, slug HAVING COUNT(*) > 1")
if dupes:
    failures.append(f"duplicate page addresses: {dupes[:5]}")

# 2b. No legislator page may collide with a chamber page (/pa/senate/ etc.).
reserved = ("senate", "house", "assembly", "legislature", "council", "calendar")
clash = q(f"SELECT state, slug FROM legislators WHERE slug IN ({','.join('?' * len(reserved))})", *reserved)
if clash:
    failures.append(f"legislator page addresses clash with chamber pages: {clash}")

# 3. Every state and DC/PR present, with a plausible number of members.
counts = dict(q("SELECT state, COUNT(*) FROM legislators GROUP BY state"))
if len(counts) < 52:
    failures.append(f"only {len(counts)} jurisdictions present (expected 52)")
total = sum(counts.values())
if not 7000 <= total <= 7600:
    failures.append(f"total legislators {total} outside expected range 7,000-7,600")

# 4. Compare with the last good build: catch a state suddenly losing members.
try:
    with open(BASELINE) as fh:
        base = json.load(fh)
    for state, n in counts.items():
        old = base.get(state)
        if old and abs(n - old) / old > MAX_CHANGE:
            failures.append(f"{state.upper()}: {old} -> {n} members (more than {MAX_CHANGE:.0%} change)")
except FileNotFoundError:
    warnings.append("no baseline yet; writing one now")

# 5. Soft checks: worth a look, but don't block publishing.
no_contact = q("SELECT COUNT(*) FROM legislators WHERE email IS NULL AND id NOT IN (SELECT legislator_id FROM offices)")[0][0]
if no_contact:
    warnings.append(f"{no_contact} legislators have no email or office contact")
no_photo = q("SELECT COUNT(*) FROM legislators WHERE image IS NULL")[0][0]
if no_photo:
    warnings.append(f"{no_photo} legislators have no photo")

for w in warnings:
    print("WARNING:", w)
if failures:
    for f in failures:
        print("FAILED:", f)
    sys.exit(1)

with open(BASELINE, "w") as fh:
    json.dump(counts, fh, indent=1, sort_keys=True)
print(f"All checks passed: {total} legislators in {len(counts)} jurisdictions.")
