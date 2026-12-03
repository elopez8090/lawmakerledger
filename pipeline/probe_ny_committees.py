"""Probe: list every State filer whose name contains the last name of an unmatched NY legislator."""
import json, re, sys, time, urllib.parse, urllib.request
sys.path.insert(0, "pipeline")
FILERS = "https://data.ny.gov/resource/7x2g-h32p.json"
TX = "https://data.ny.gov/resource/e9ss-239a.json"
missing = re.findall(r"^- (.+?) — (\w+) district (\S+) — slug `(.+?)`", open("reports/ny_committee_review.md").read(), re.M)
out = []
def q(url, **p):
    with urllib.request.urlopen(url + "?" + urllib.parse.urlencode({f"${k}": v for k, v in p.items()}), timeout=200) as r:
        return json.load(r)
for name, ch, dist, slug in missing[:101]:
    last = name.split()[-1].split("-")[-1].replace("'", "''").upper()
    rows = q(FILERS, select="filer_id,filer_name,compliance_type_desc,committee_type_desc,office_desc,district,filer_status,filer_type_desc",
             where=f"upper(filer_name) like '%{last}%'", limit=40)
    ids = [r["filer_id"] for r in rows]
    act = {}
    if ids:
        for r in q(TX, select="filer_id,sum(org_amt) as amt", where="election_year in(2025,2026) AND filing_sched_abbrev in('A','B','C') AND filer_id in(" + ",".join(f"'{i}'" for i in ids) + ")", group="filer_id"):
            act[r["filer_id"]] = r["amt"]
    out.append({"legislator": name, "chamber": ch, "district": dist,
                "filers": [{**{k: r.get(k) for k in ("filer_id", "filer_name", "compliance_type_desc", "committee_type_desc", "office_desc", "district", "filer_status", "filer_type_desc")}, "cycle_amt": act.get(r["filer_id"])} for r in rows]})
    time.sleep(0.5)
json.dump(out, open("reports/ny_probe/unmatched_committees.json", "w"), indent=1)
print("done", len(out))
