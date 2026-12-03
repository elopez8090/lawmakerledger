"""One-time probe: save small samples of New York data so we can design the import.

Writes reports/ny_probe/*.json. API keys are never written to disk.
"""
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

OUT = "reports/ny_probe"
os.makedirs(OUT, exist_ok=True)
NY_KEY = os.environ.get("NY_OPENLEG_API_KEY", "")
OS_KEY = os.environ.get("OPENSTATES_API_KEY", "")


def get(url, params, headers=None):
    q = urllib.parse.urlencode(params, doseq=True)
    req = urllib.request.Request(f"{url}?{q}", headers={"User-Agent": "LawmakerLedger probe", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        return {"error": e.code, "body": e.read().decode()[:500]}


def save(name, data, note=""):
    with open(f"{OUT}/{name}.json", "w") as fh:
        json.dump({"note": note, "data": data}, fh, indent=1)
    print("saved", name, flush=True)


NY = "https://legislation.nysenate.gov/api/3"
k = {"key": NY_KEY}

# Members
save("members_2025_all", get(f"{NY}/members/2025", {**k, "limit": 1000, "full": "true"}), "all members 2025 session")
save("members_2025_assembly", get(f"{NY}/members/2025/assembly", {**k, "limit": 3, "full": "true"}))

# Bills: a page of recent bills, then full detail for a few that have votes
listing = get(f"{NY}/bills/2025", {**k, "limit": 200, "offset": 1, "sort": "status.actionDate:DESC"})
if "error" in listing:
    print("sorted listing failed:", listing["error"], flush=True)
    listing = get(f"{NY}/bills/2025", {**k, "limit": 200, "offset": 4000})
save("bills_2025_listing_head", {kk: vv for kk, vv in listing.items() if kk != "result"} |
     {"first_items": (listing.get("result") or {}).get("items", [])[:3]})
details, found_assembly_floor = [], False
for item in (listing.get("result") or {}).get("items", [])[:200]:
    pn = item.get("basePrintNo") or item.get("printNo")
    if not pn:
        continue
    b = get(f"{NY}/bills/2025/{pn}", {**k, "view": "no_fulltext"})
    time.sleep(0.25)
    res = b.get("result") or {}
    votes = (res.get("votes") or {}).get("items", [])
    if votes:
        details.append(res)
        if pn.startswith("A") and any(v.get("voteType") == "FLOOR" for v in votes):
            found_assembly_floor = True
    if len(details) >= 6 and found_assembly_floor:
        break
save("bill_details_with_votes", details[:6], f"found_assembly_bill_with_floor_vote={found_assembly_floor}")

# Updates feed shape
save("bill_updates_sample", get(f"{NY}/bills/updates", {**k, "limit": 3}))

# Open States: do NY bills carry Assembly roll calls?
OS = "https://v3.openstates.org/bills"
osb = get(OS, {"jurisdiction": "ny", "session": "2025-2026", "per_page": 5, "sort": "latest_action_desc",
               "include": ["votes", "sponsorships"], "action_since": "2026-03-01"},
          headers={"X-API-KEY": OS_KEY})
slim = []
for b in (osb.get("results") or []):
    slim.append({"identifier": b.get("identifier"), "from_organization": (b.get("from_organization") or {}).get("name"),
                 "votes": [{"org": (v.get("organization") or {}).get("name"), "motion": v.get("motion_text"),
                            "date": v.get("start_date"), "counts": v.get("counts"),
                            "n_person_votes": len(v.get("votes") or []),
                            "sample_person_votes": (v.get("votes") or [])[:3]} for v in b.get("votes", [])]})
save("openstates_ny_bills_votes", {"pagination": osb.get("pagination"), "bills": slim, "error": osb.get("error")})
print("done")
