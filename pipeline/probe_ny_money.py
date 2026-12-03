"""Probe: New York campaign finance on data.ny.gov (Socrata). Saves code lists and samples.
Only aggregates and committee/filer records are saved; no individual donor rows."""
import json, os, time, urllib.parse, urllib.request

OUT = "reports/ny_probe"
os.makedirs(OUT, exist_ok=True)
TX = "https://data.ny.gov/resource/e9ss-239a.json"
FILERS = "https://data.ny.gov/resource/7x2g-h32p.json"


def q(url, **params):
    full = url + "?" + urllib.parse.urlencode({f"${k}": v for k, v in params.items()})
    req = urllib.request.Request(full, headers={"User-Agent": "LawmakerLedger probe"})
    t = time.time()
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            data = json.load(r)
    except Exception as e:  # noqa
        data = {"error": str(e)[:300]}
    print(f"{time.time()-t:5.1f}s {full[:140]}", flush=True)
    return data


out = {}
out["sched_codes_2026"] = q(TX, select="filing_sched_abbrev,filing_sched_desc,count(*) as n,sum(org_amt) as amt",
                            where="election_year=2026", group="filing_sched_abbrev,filing_sched_desc", order="filing_sched_abbrev")
out["contributor_types_2026"] = q(TX, select="filing_sched_abbrev,cntrbr_type_desc,count(*) as n,sum(org_amt) as amt",
                                  where="election_year=2026 AND filing_sched_abbrev in('A','B','C','D')",
                                  group="filing_sched_abbrev,cntrbr_type_desc", order="n DESC", limit=100)
out["filing_types_2026"] = q(TX, select="election_type,filing_abbrev,filing_desc,filing_cat_desc,count(*) as n",
                             where="election_year=2026", group="election_type,filing_abbrev,filing_desc,filing_cat_desc", order="n DESC", limit=60)
out["flags_2026"] = q(TX, select="r_itemized,r_in_district,r_amend,count(*) as n",
                      where="election_year=2026 AND filing_sched_abbrev in('A','B','C')", group="r_itemized,r_in_district,r_amend", limit=50)
out["filer_offices"] = q(FILERS, select="office_desc,compliance_type_desc,committee_type_desc,count(*) as n",
                         where="filer_type_desc='State' AND filer_status='ACTIVE'",
                         group="office_desc,compliance_type_desc,committee_type_desc", order="n DESC", limit=80)
out["filer_sample_senate"] = q(FILERS, select="filer_id,filer_name,compliance_type_desc,committee_type_desc,office_desc,district,filer_status",
                               where="office_desc like '%Senat%' AND filer_status='ACTIVE'", limit=12)
out["filer_sample_assembly"] = q(FILERS, select="filer_id,filer_name,compliance_type_desc,committee_type_desc,office_desc,district,filer_status",
                                 where="office_desc like '%Assembl%' AND filer_status='ACTIVE'", limit=12)
# One known senator: what filers and 2025-26 receipts do they have?
out["gounardes_filers"] = q(FILERS, where="upper(filer_name) like '%GOUNARDES%'", limit=10)
out["gounardes_receipts_by_type"] = q(TX, select="filer_id,cand_comm_name,election_year,filing_sched_abbrev,cntrbr_type_desc,count(*) as n,sum(org_amt) as amt",
                                      where="upper(cand_comm_name) like '%GOUNARDES%' AND election_year in(2025,2026)",
                                      group="filer_id,cand_comm_name,election_year,filing_sched_abbrev,cntrbr_type_desc", limit=80)
with open(f"{OUT}/ny_money_probe.json", "w") as fh:
    json.dump(out, fh, indent=1)
print("done")
