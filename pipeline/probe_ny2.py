"""Probe 2: does Open States have New York ASSEMBLY roll-call votes? Counts votes by chamber."""
import json, os, time, urllib.parse, urllib.request, collections
KEY = os.environ.get("OPENSTATES_API_KEY", "")
counts, samples = collections.Counter(), []
for page in (1, 2, 3):
    q = urllib.parse.urlencode({"jurisdiction": "ny", "session": "2025-2026", "per_page": 20, "page": page,
                                "sort": "latest_action_desc", "include": ["votes"], "action_since": "2026-05-15"}, doseq=True)
    req = urllib.request.Request("https://v3.openstates.org/bills?" + q, headers={"X-API-KEY": KEY})
    with urllib.request.urlopen(req, timeout=90) as r:
        data = json.load(r)
    for b in data.get("results", []):
        for v in b.get("votes", []):
            org = (v.get("organization") or {}).get("name")
            counts[org] += 1
            if org and org != "Senate" and len(samples) < 3:
                samples.append({"bill": b["identifier"], "motion": v.get("motion_text"), "date": v.get("start_date"),
                                "counts": v.get("counts"), "n_people": len(v.get("votes") or []),
                                "linked_people": sum(1 for x in v.get("votes") or [] if (x.get("voter") or {}).get("id")),
                                "sources": v.get("sources")})
    time.sleep(7)
os.makedirs("reports/ny_probe", exist_ok=True)
json.dump({"votes_by_chamber": counts, "non_senate_samples": samples}, open("reports/ny_probe/openstates_vote_chambers.json", "w"), indent=1)
print(counts)
