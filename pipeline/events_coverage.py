"""One-time check: which states have usable legislative event data in Open States?

Counts, for each state, the events (hearings, meetings, floor sessions) Open States
has for the past year and for the next 90 days, and how many name a committee or
list bills. Writes reports/events_coverage.md.

Needs the OPENSTATES_API_KEY environment variable (a GitHub Actions secret).
"""

import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(__file__))
from jurisdictions import STATES  # noqa: E402

KEY = os.environ.get("OPENSTATES_API_KEY")
if not KEY:
    sys.exit("OPENSTATES_API_KEY is not set. Add it as a GitHub Actions secret.")

API = "https://v3.openstates.org/events"
PAUSE = 6.5  # seconds between requests, to stay under the free plan's rate limit


def get(params, tries=5):
    url = API + "?" + urllib.parse.urlencode(params, doseq=True)
    last = "rate limited"
    for attempt in range(tries):
        req = urllib.request.Request(url, headers={"X-API-KEY": KEY, "User-Agent": "LawmakerLedger coverage check"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(30 * (attempt + 1))
                continue
            body = e.read().decode()[:300]
            return {"error": f"HTTP {e.code}: {body}"}
        except Exception as e:  # network hiccup
            time.sleep(10)
            last = str(e)
    return {"error": f"gave up: {last}"}


today = dt.date.today()
year_ago = (today - dt.timedelta(days=365)).isoformat()
ahead = (today + dt.timedelta(days=90)).isoformat()

rows = []
for code, name in sorted(STATES.items(), key=lambda kv: kv[1]):
    past = get({"jurisdiction": code, "after": year_ago, "before": today.isoformat(),
                "per_page": 20, "include": ["participants", "agenda"]})
    time.sleep(PAUSE)
    upcoming = get({"jurisdiction": code, "after": today.isoformat(), "before": ahead, "per_page": 20})
    time.sleep(PAUSE)
    if "error" in past:
        rows.append((name, "error", "", "", "", past["error"]))
        print(name, past["error"], flush=True)
        continue
    n_past = past.get("pagination", {}).get("total_items", 0)
    n_up = upcoming.get("pagination", {}).get("total_items", 0) if "error" not in upcoming else "error"
    sample = past.get("results", [])
    with_cmte = sum(1 for e in sample if any(p.get("entity_type") == "organization" for p in e.get("participants", [])))
    with_bills = sum(1 for e in sample if any(a.get("related_entities") for a in e.get("agenda", [])))
    k = len(sample) or 1
    last = max((e.get("start_date", "")[:10] for e in sample), default="")
    rows.append((name, n_past, n_up, f"{100 * with_cmte // k}%", f"{100 * with_bills // k}%", last))
    print(name, n_past, n_up, flush=True)


def grade(r):
    if r[1] == "error":
        return "?"
    return "Good" if r[1] >= 200 else "Some" if r[1] >= 20 else "None"


os.makedirs("reports", exist_ok=True)
with open("reports/events_coverage.md", "w") as fh:
    fh.write(f"# Open States event coverage, checked {today.isoformat()}\n\n")
    fh.write("Events = committee hearings, meetings and floor sessions. 'Committee' and 'Bills' = share of a "
             "sample of past events that name a committee or list bills on the agenda.\n\n")
    fh.write("| State | Coverage | Past 12 months | Next 90 days | Committee named | Bills listed | Latest sampled |\n")
    fh.write("| --- | --- | --- | --- | --- | --- | --- |\n")
    for r in rows:
        fh.write(f"| {r[0]} | {grade(r)} | {r[1]} | {r[2]} | {r[3]} | {r[4]} | {r[5]} |\n")
print("Wrote reports/events_coverage.md")
