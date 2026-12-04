"""One-off probe: how good is Open States bill + vote data in candidate states?

For each state: latest regular session, total bills, and for a sample of the most
recently updated bills, how many have roll-call votes and how many of those votes have
voters linked to Open States person IDs (needed to show a legislator's voting record).
Output: reports/state_probe.json + reports/state_probe.md
"""
import json
import os
import time
import urllib.parse
import urllib.request

KEY = os.environ["OPENSTATES_API_KEY"]
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATES = ["fl"]


def api(path, **params):
    q = urllib.parse.urlencode(params, doseq=True)
    for attempt in range(2):
        try:
            req = urllib.request.Request(f"https://v3.openstates.org{path}?{q}", headers={"X-API-KEY": KEY})
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.load(r)
        except Exception as e:  # noqa
            print("  retry", path, e, flush=True)
            time.sleep(8 * (attempt + 1))
    return {}


out = {}
for st in STATES:
    j = api(f"/jurisdictions/ocd-jurisdiction/country:us/state:{st}/government", include="legislative_sessions")
    sessions = [s for s in j.get("legislative_sessions", []) if s.get("classification") in ("primary", None, "")]
    sessions = sessions or j.get("legislative_sessions", [])
    sessions.sort(key=lambda s: s.get("start_date") or s["identifier"])
    recent = [s["identifier"] for s in sessions if s["identifier"].startswith(("2025", "2026"))][-3:] or [s["identifier"] for s in sessions[-2:]]
    row_all = [s["identifier"] for s in sessions[-8:]]
    print("sessions:", row_all, flush=True)
    row = {"sessions": recent}
    for sess in recent:
        first = api("/bills", jurisdiction=st, session=sess, per_page=1, page=1)
        total = first.get("pagination", {}).get("total_items", 0)
        bills_with_votes = votes = linked = voters = 0
        sample = 0
        for page in (1,):
            b = api("/bills", jurisdiction=st, session=sess, sort="updated_desc", per_page=20, page=page, include="votes")
            for bill in b.get("results", []):
                sample += 1
                vs = bill.get("votes", [])
                if vs:
                    bills_with_votes += 1
                for v in vs:
                    votes += 1
                    for pv in v.get("votes", []):
                        voters += 1
                        if (pv.get("voter") or {}).get("id"):
                            linked += 1
            time.sleep(3)
        row[sess] = {"total_bills": total, "sample": sample, "sample_with_votes": bills_with_votes,
                     "votes_in_sample": votes, "voter_rows": voters, "voter_rows_linked": linked}
        print(st, sess, row[sess], flush=True)
    out[st] = row

os.makedirs(os.path.join(ROOT, "reports"), exist_ok=True)
json.dump(out, open(os.path.join(ROOT, "reports", "state_probe.json"), "w"), indent=1)
with open(os.path.join(ROOT, "reports", "state_probe.md"), "w") as fh:
    fh.write("| state | session | bills | sample with votes | roll calls | voters linked |\n|---|---|---|---|---|---|\n")
    for st, row in out.items():
        for sess in row["sessions"]:
            r = row[sess]
            pct = f"{100 * r['voter_rows_linked'] / r['voter_rows']:.0f}%" if r["voter_rows"] else "-"
            fh.write(f"| {st} | {sess} | {r['total_bills']} | {r['sample_with_votes']}/{r['sample']} | {r['votes_in_sample']} | {pct} |\n")
