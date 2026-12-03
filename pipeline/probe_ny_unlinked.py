"""One-off probe: find possible campaign committees for NY legislators not yet linked.

For each legislator listed in reports/ny_committee_review.md, list every state filer whose
name contains their surname, with contributions by election year (2023-2026). Also tries the
Board of Elections candidate/committee link files. Output: reports/ny_probe/unlinked.json
Nothing here is published; a person reviews it and writes overrides by hand.
"""
import io
import json
import os
import re
import sqlite3
import urllib.request
import zipfile

import fetch_money as fm

ROOT = fm.ROOT
OUT = os.path.join(ROOT, "reports", "ny_probe", "unlinked.json")

review = open(fm.REVIEW).read().split("## Legislators with no committee found", 1)[1]
slugs = re.findall(r"slug `([^`]+)`", review)
con = sqlite3.connect(fm.DB)
con.row_factory = sqlite3.Row
legs = [dict(r) for r in con.execute(
    f"SELECT slug,name,given_name,family_name,chamber,district FROM legislators WHERE state='ny' AND slug IN ({','.join('?'*len(slugs))})", slugs)]

result = {"legislators": [], "link_files": {}}
for leg in legs:
    last = (leg["family_name"] or leg["name"].split()[-1])
    # use the longest word of the surname (handles hyphens and apostrophes)
    key = max(re.findall(r"[A-Za-z]+", last), key=len).upper()
    filers = fm.soql_all(fm.FILERS, select="filer_id,filer_name,compliance_type_desc,committee_type_desc,office_desc,district,filer_status",
                         where=f"filer_type_desc='State' AND upper(filer_name) like '%{key}%'")
    ids = [f["filer_id"] for f in filers]
    years = {}
    for part in fm.chunks(ids):
        for r in fm.soql_all(fm.TX, select="filer_id,election_year,count(*) as n,sum(org_amt) as amt",
                             where=f"election_year >= 2023 AND filing_sched_abbrev in('A','B','C','D') AND filer_id in{fm.in_list(part)}",
                             group="filer_id,election_year"):
            years.setdefault(r["filer_id"], {})[r["election_year"]] = round(float(r["amt"] or 0), 2)
    for f in filers:
        f["contrib_by_year"] = years.get(f["filer_id"], {})
    # keep: candidate records, and committees with any money since 2023 or whose name has the first name too
    first = (leg["given_name"] or leg["name"]).split()[0].upper()
    keep = [f for f in filers if f["compliance_type_desc"] == "CANDIDATE" and f.get("office_desc") in ("Member of Assembly", "State Senator")
            or f["contrib_by_year"] or first in (f["filer_name"] or "").upper()]
    result["legislators"].append({**leg, "search": key, "filers": keep})
    print(leg["name"], key, len(filers), "->", len(keep), flush=True)

# Board of Elections candidate <-> committee link files (if reachable)
for url in ("https://publicreporting.elections.ny.gov/DownloadCampaignFinanceData/DownloadZipFile?lstDateType=--lstDateType--&lstUCYearType=&lstFilingDesc=-+Select+-&dtFrom=&dtTo=&lstElectionYear=&ddlFilerType=&strFileName=Commcand.zip",
            "https://cfapp.elections.ny.gov/NYSBOE/download/ZipDataFiles/commcand.zip"):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "LawmakerLedger probe"}), timeout=120) as r:
            blob = r.read()
        z = zipfile.ZipFile(io.BytesIO(blob))
        keys = {l["search"] for l in result["legislators"]}
        rows = []
        for name in z.namelist():
            text = z.read(name).decode("latin-1", "ignore")
            if not rows:
                result["link_files"].setdefault("header_" + url[-20:], text.splitlines()[:2])
            rows += [ln for ln in text.splitlines() if any(k in ln.upper() for k in keys)]
        result["link_files"][url] = {"files": z.namelist(), "matching_rows": rows[:3000]}
        print("link file OK", url, len(rows), flush=True)
    except Exception as e:
        result["link_files"][url] = {"error": str(e)[:300]}
        print("link file failed", url, e, flush=True)

os.makedirs(os.path.dirname(OUT), exist_ok=True)
json.dump(result, open(OUT, "w"), indent=1)
