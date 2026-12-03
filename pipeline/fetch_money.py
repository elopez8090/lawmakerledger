"""Campaign money for New York legislators, as AGGREGATES ONLY.

Donor policy (site-wide): no individual donor is ever named. We publish totals,
donor-type mix, gift-size bands, in-state share and the names of ORGANIZATIONS
that gave (PACs, companies, unions, LLCs, associations). Every legislator page links
to the official Board of Elections records for each committee counted.

Source: NYS Board of Elections data on data.ny.gov (updated daily)
  transactions  e9ss-239a   (Campaign Finance Disclosure Reports Data: Beginning 1999)
  filers        7x2g-h32p   (Campaign Finance Filer Data: Beginning 1974)

Matching committees to legislators:
  A committee counts for a legislator only if it is a single-candidate or public
  campaign finance committee with contributions in the cycle, AND either
  (a) the Board of Elections itself links it to the legislator (its "Disclosure Reported
      By" list, copied by hand into pipeline/overrides/ny_committees.csv; shared party /
      multi-candidate committees are left out), or
  (b) its name contains the legislator's last name AND first name (or nickname) as whole
      words and matches no other current legislator.
  reports/ny_committee_review.md lists anything to check by hand.

Writes pipeline/cache/money_ny.json (aggregates only; kept in the GitHub Actions cache) and
site/src/data/money/ny.json. If the API fails, the last good copy is reused.
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import os
import sys
import re
import sqlite3
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, "data", "ledger.sqlite")
CACHE = os.path.join(ROOT, "pipeline", "cache", "money_ny.json")
OUT = os.path.join(ROOT, "site", "src", "data", "money", "ny.json")
REVIEW = os.path.join(ROOT, "reports", "ny_committee_review.md")
OVERRIDES = os.path.join(ROOT, "pipeline", "overrides", "ny_committees.csv")

TX = "https://data.ny.gov/resource/e9ss-239a.json"
FILERS = "https://data.ny.gov/resource/7x2g-h32p.json"
TOKEN = os.environ.get("NY_SOCRATA_APP_TOKEN", "")   # optional; raises rate limits

CYCLE = {"label": "2026 election cycle", "years": [2025, 2026]}
COMMITTEE_TYPES = ("Authorized Single Candidate Committee", "Public Campaign Finance Committee")
CONTRIB_SCHEDS = ("A", "B", "C", "D")   # money and in-kind contributions received

# Common short forms people use on committee names.
NICKNAMES = {
    "robert": ["bob", "rob", "bobby"], "william": ["bill", "will", "billy"], "james": ["jim", "jimmy", "jamie"],
    "joseph": ["joe", "joey"], "michael": ["mike"], "thomas": ["tom", "tommy"], "richard": ["rich", "dick", "rick"],
    "anthony": ["tony"], "christopher": ["chris"], "daniel": ["dan", "danny"], "edward": ["ed", "eddie"],
    "jonathan": ["jon"], "kenneth": ["ken", "kenny"], "matthew": ["matt"], "nicholas": ["nick"], "patrick": ["pat"],
    "peter": ["pete"], "samuel": ["sam"], "stephen": ["steve"], "steven": ["steve"], "timothy": ["tim"],
    "elizabeth": ["liz", "beth"], "jennifer": ["jen", "jenn"], "katherine": ["kathy", "kate", "katie"],
    "catherine": ["cathy", "kate"], "patricia": ["pat", "patty"], "deborah": ["deb", "debbie"],
    "rebecca": ["becky"], "kimberly": ["kim"], "alexander": ["alex"], "alexandra": ["alex"], "benjamin": ["ben"],
    "gregory": ["greg"], "jacob": ["jake"], "joshua": ["josh"], "lawrence": ["larry"], "phillip": ["phil"],
    "philip": ["phil"], "ronald": ["ron"], "zachary": ["zach"], "andrew": ["andy"], "charles": ["chuck", "charlie"],
}


def soql(url, **params):
    q = urllib.parse.urlencode({f"${k}": v for k, v in params.items()})
    headers = {"User-Agent": "LawmakerLedger nightly"}
    if TOKEN:
        headers["X-App-Token"] = TOKEN
    for attempt in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(f"{url}?{q}", headers=headers), timeout=300) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503) and attempt < 3:
                time.sleep(30 * (attempt + 1))
                continue
            raise RuntimeError(f"HTTP {e.code}: {e.read().decode()[:200]}")
        except urllib.error.URLError:
            time.sleep(20)
    raise RuntimeError("gave up")


def soql_all(url, page=50000, **params):
    rows, offset = [], 0
    while True:
        chunk = soql(url, limit=page, offset=offset, **params)
        rows.extend(chunk)
        if len(chunk) < page:
            return rows
        offset += page


def words(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return set(re.findall(r"[a-z]+", s))


REVERSE_NICK = defaultdict(set)
for full, nicks in NICKNAMES.items():
    for n in nicks:
        REVERSE_NICK[n].add(full)
REVERSE_NICK["ed"] |= {"edwin", "edgar"}
REVERSE_NICK["al"] |= {"albert", "alan", "allen", "alfred"}
REVERSE_NICK["dave"] |= {"david"}
REVERSE_NICK["doug"] |= {"douglas"}
REVERSE_NICK["chris"] |= {"christine", "christina"}


def first_names(given):
    g = unicodedata.normalize("NFKD", (given or "").split()[0] if given else "").encode("ascii", "ignore").decode().lower()
    short_forms = {n for n, fulls in REVERSE_NICK.items() if g in fulls}   # e.g. david -> dave
    return {g, *NICKNAMES.get(g, []), *REVERSE_NICK.get(g, set()), *short_forms} - {""}


def in_list(ids):
    return "(" + ",".join(f"'{i}'" for i in ids) + ")"


def chunks(seq, n=150):
    seq = list(seq)
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


def overrides_sha():
    import hashlib
    if not os.path.exists(OVERRIDES):
        return ""
    with open(OVERRIDES, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def load_overrides():
    adds, removes = defaultdict(set), defaultdict(set)
    if os.path.exists(OVERRIDES):
        with open(OVERRIDES) as fh:
            for row in csv.DictReader(r for r in fh if not r.startswith("#")):
                (adds if row["action"].strip() == "add" else removes)[row["legislator_slug"].strip()].add(row["filer_id"].strip())
    return adds, removes


def chamber_hint(name_words):
    if name_words & {"senate", "senator", "sen"}:
        return "State Senator"
    if name_words & {"assembly", "assemblyman", "assemblywoman", "assemblymember", "ad"}:
        return "Member of Assembly"
    return None


def match_committees(legislators, committees, candidates):
    """Return {legislator_id: [filer_id,...]}, plus review notes.

    A committee counts for a legislator if either:
    1. The Board of Elections itself links it to them (pipeline/overrides/ny_committees.csv,
       copied by hand from the BOE "Disclosure Reported By" list), or
    2. Rule A: the committee name has both their last name and first name (or nickname),
       and no other legislator also matches it. (The BOE list misses some newer
       public-financing committees, e.g. "Stirpe for Assembly", so rule A fills that gap.)
    A surname-only rule was tried and removed: it attached other people's committees
    (e.g. "Judy Kim for Supreme Court" to Ron Kim). Only own-committee types with money
    in the cycle are kept (checked in fetch())."""
    by_leg, claims = defaultdict(list), defaultdict(list)
    adds, removes = load_overrides()
    slug_to_id = {l["slug"]: l["id"] for l in legislators}

    def surname(leg):
        return words(leg["family_name"] or leg["name"].split()[-1])

    for c in committees:
        cw = words(c["filer_name"])
        for leg in legislators:
            last = surname(leg)
            if last and last <= cw and first_names(leg["given_name"] or leg["name"]) & cw:
                claims[c["filer_id"]].append(leg["id"])              # rule A
    review = []
    for fid, legs in claims.items():
        if len(legs) == 1:
            by_leg[legs[0]].append(fid)
        else:
            review.append((fid, legs))
    for slug, fids in adds.items():
        if slug in slug_to_id:
            by_leg[slug_to_id[slug]].extend(f for f in sorted(fids) if f not in by_leg[slug_to_id[slug]])
    for slug, fids in removes.items():
        if slug in slug_to_id:
            by_leg[slug_to_id[slug]] = [f for f in by_leg[slug_to_id[slug]] if f not in fids]
    return by_leg, review


def fetch():
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    legislators = [dict(r) for r in con.execute(
        "SELECT id, slug, name, given_name, family_name, chamber, district FROM legislators WHERE state='ny'")]

    years = ",".join(str(y) for y in CYCLE["years"])
    types = ",".join(f"'{t}'" for t in COMMITTEE_TYPES)
    committees = soql_all(FILERS, select="filer_id,filer_name,committee_type_desc,filer_status",
                          where=f"compliance_type_desc='COMMITTEE' AND filer_type_desc='State' AND committee_type_desc in({types})")
    ids = [c["filer_id"] for c in committees]
    active = set()
    for part in chunks(ids, 200):
        for r in soql_all(TX, select="filer_id,sum(org_amt) as amt", group="filer_id",
                          where=f"election_year in({years}) AND filing_sched_abbrev in('A','B','C','D') AND filer_id in{in_list(part)}"):
            if float(r.get("amt") or 0) > 0:
                active.add(r["filer_id"])
    committees = [c for c in committees if c["filer_id"] in active]
    print(f"{len(committees)} candidate committees with contributions in the cycle", flush=True)

    candidates = soql_all(FILERS, select="filer_id,filer_name,office_desc,district,filer_status",
                          where="compliance_type_desc='CANDIDATE' AND filer_type_desc='State' AND filer_status='ACTIVE' "
                                "AND office_desc in('State Senator','Member of Assembly')")
    by_leg, review = match_committees(legislators, committees, candidates)
    # Hand-added links (overrides) only count if they are the candidate's own committee type
    # and raised money this cycle, the same tests every automatic match passes.
    eligible = {c["filer_id"] for c in committees}
    for leg_id in list(by_leg):
        dropped = [f for f in by_leg[leg_id] if f not in eligible]
        if dropped:
            print(f"  skipped linked filers with no own-committee money this cycle: {dropped}", flush=True)
        by_leg[leg_id] = [f for f in by_leg[leg_id] if f in eligible]
        if not by_leg[leg_id]:
            del by_leg[leg_id]
    matched = sorted({f for fs in by_leg.values() for f in fs})
    print(f"matched {len(matched)} committees to {len(by_leg)} of {len(legislators)} legislators; "
          f"{len(review)} committees need review", flush=True)

    sched_types = defaultdict(list)
    sizes, states, district, orgs, spending = (defaultdict(list) for _ in range(5))
    base = f"election_year in({years})"
    for part in chunks(matched):
        f = f"filer_id in{in_list(part)}"
        for r in soql_all(TX, select="filer_id,filing_sched_abbrev,cntrbr_type_desc,r_itemized,count(*) as n,sum(org_amt) as amt",
                          where=f"{base} AND {f} AND filing_sched_abbrev in('A','B','C','D','S')",
                          group="filer_id,filing_sched_abbrev,cntrbr_type_desc,r_itemized"):
            sched_types[r["filer_id"]].append(r)
        for r in soql_all(TX, select="filer_id,case(org_amt < 100, 'a', org_amt < 250, 'b', org_amt < 1000, 'c', true, 'd') as band,count(*) as n,sum(org_amt) as amt",
                          where=f"{base} AND {f} AND filing_sched_abbrev='A' AND cntrbr_type_desc='Individual' AND r_itemized='Y'",
                          group="filer_id,band"):
            sizes[r["filer_id"]].append(r)
        for r in soql_all(TX, select="filer_id,case(flng_ent_state = 'NY', 'NY', true, 'other') as st,count(*) as n,sum(org_amt) as amt",
                          where=f"{base} AND {f} AND filing_sched_abbrev in('A','B','C') AND r_itemized='Y'",
                          group="filer_id,st"):
            states[r["filer_id"]].append(r)
        # Organizations only (corporations + "all other"): never Schedule A individuals.
        for r in soql_all(TX, select="filer_id,flng_ent_name,cntrbr_type_desc,filing_sched_abbrev,count(*) as n,sum(org_amt) as amt",
                          where=f"{base} AND {f} AND filing_sched_abbrev in('B','C') AND flng_ent_name IS NOT NULL",
                          group="filer_id,flng_ent_name,cntrbr_type_desc,filing_sched_abbrev"):
            orgs[r["filer_id"]].append(r)
        for r in soql_all(TX, select="filer_id,filing_sched_abbrev,sum(org_amt) as amt",
                          where=f"{base} AND {f} AND filing_sched_abbrev in('F','T','M')", group="filer_id,filing_sched_abbrev"):
            spending[r["filer_id"]].append(r)

    names = {c["filer_id"]: c for c in committees}
    return {
        "fetched_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "cycle": CYCLE, "legislators": {k: v for k, v in by_leg.items()},
        "committees": {fid: {"name": names[fid]["filer_name"].strip(), "type": names[fid]["committee_type_desc"],
                             "status": names[fid].get("filer_status")} for fid in matched if fid in names},
        "review": [{"filer_id": fid, "name": names[fid]["filer_name"].strip(), "legislators": legs} for fid, legs in review],
        "raw": {"types": sched_types, "sizes": sizes, "states": states, "district": district, "orgs": orgs, "spending": spending},
    }


# ---------------------------------------------------------------- shaping
TYPE_GROUP = {
    "Individual": "individuals", "Partnership including LLPs": "businesses", "Sole Proprietorship": "businesses",
    "Candidate/Candidate Spouse": "self", "Candidate Family Member": "self",
    "Political Action Committee (PAC)": "pacs", "Political Committee": "political",
    "Professional/Limited Liability Company (PLLC/LLC)": "businesses", "Union": "unions",
    "Association": "associations", "Other": "other", "Corporation": "businesses",
}
GROUP_LABEL = {"individuals": "Individuals", "unitemized": "Small donors (under $100, not itemized)",
               "businesses": "Businesses (corporations, LLCs, partnerships)", "pacs": "PACs", "political": "Party and political committees",
               "unions": "Unions", "associations": "Associations", "self": "Candidate and family",
               "inkind": "In-kind (goods and services)", "other": "Other"}
BAND_LABEL = {"a": "Under $100", "b": "$100–249", "c": "$250–999", "d": "$1,000 or more"}


def f2(x):
    return round(float(x or 0), 2)


def shape(raw_all, legislators_db):
    raw = raw_all["raw"]
    out = {}
    for leg_id, fids in raw_all["legislators"].items():
        if leg_id not in legislators_db:
            continue
        groups, total, count = defaultdict(float), 0.0, 0
        public = 0.0
        for fid in fids:
            for r in raw["types"].get(fid, []):
                amt, n = float(r.get("amt") or 0), int(r.get("n") or 0)
                s = r.get("filing_sched_abbrev")
                if s == "S":
                    public += amt
                    continue
                if s == "D":
                    g = "inkind"
                elif s == "A" and r.get("r_itemized") == "N":
                    g = "unitemized"
                elif s == "B":
                    g = "businesses"
                else:
                    g = TYPE_GROUP.get(r.get("cntrbr_type_desc") or "", "other")
                groups[g] += amt
                total += amt
                count += n
        bands, ny, other, ind_in, ind_out = defaultdict(float), 0.0, 0.0, 0.0, 0.0
        for fid in fids:
            for r in raw["sizes"].get(fid, []):
                bands[r["band"]] += float(r.get("amt") or 0)
            for r in raw["states"].get(fid, []):
                if r["st"] == "NY":
                    ny += float(r.get("amt") or 0)
                else:
                    other += float(r.get("amt") or 0)
            for r in raw["district"].get(fid, []):
                if r.get("r_in_district") == "Y":
                    ind_in += float(r.get("amt") or 0)
                elif r.get("r_in_district") == "N":
                    ind_out += float(r.get("amt") or 0)
        org_tot = defaultdict(lambda: {"amt": 0.0, "n": 0, "type": ""})
        for fid in fids:
            for r in raw["orgs"].get(fid, []):
                name = re.sub(r"\s+", " ", r["flng_ent_name"]).strip()
                key = name.upper()
                org_tot[key]["name"] = org_tot[key].get("name") or name
                org_tot[key]["amt"] += float(r.get("amt") or 0)
                org_tot[key]["n"] += int(r.get("n") or 0)
                org_tot[key]["type"] = GROUP_LABEL[TYPE_GROUP.get(r.get("cntrbr_type_desc") or "Corporation", "businesses")]
        top_orgs = sorted(org_tot.values(), key=lambda x: -x["amt"])[:10]
        spent = sum(float(r.get("amt") or 0) for fid in fids for r in raw["spending"].get(fid, []) if r["filing_sched_abbrev"] == "F")
        out[leg_id] = {
            "total": f2(total), "count": count, "public_funds": f2(public), "spent": f2(spent),
            "groups": [{"key": k, "label": GROUP_LABEL[k], "amt": f2(v), "pct": round(100 * v / total, 1) if total else 0}
                       for k, v in sorted(groups.items(), key=lambda kv: -kv[1]) if v > 0],
            "bands": [{"label": BAND_LABEL[k], "amt": f2(bands.get(k, 0))} for k in "abcd"],
            "in_state_pct": round(100 * ny / (ny + other), 1) if ny + other else None,
            "top_orgs": [{"name": o["name"], "type": o["type"], "amt": f2(o["amt"]), "n": o["n"]} for o in top_orgs if o["amt"] > 0],
            "committees": [{"id": fid, **raw_all["committees"].get(fid, {"name": fid})} for fid in fids],
        }
    return out


def write_review(raw_all, legislators):
    names = {l["id"]: f'{l["name"]} ({l["chamber"]}, district {l["district"]})' for l in legislators}
    matched = set(raw_all["legislators"])
    missing = [l for l in legislators if l["id"] not in matched]
    os.makedirs(os.path.dirname(REVIEW), exist_ok=True)
    with open(REVIEW, "w") as fh:
        fh.write(f"# New York committee matching review ({raw_all['fetched_at'][:10]})\n\n")
        fh.write("Fix anything here in pipeline/overrides/ny_committees.csv (legislator_slug,filer_id,action[add|remove],note).\n\n")
        fh.write(f"## Committees matching more than one legislator ({len(raw_all['review'])})\n\n")
        for r in raw_all["review"]:
            fh.write(f"- {r['name']} (filer {r['filer_id']}): " + "; ".join(names.get(x, x) for x in r["legislators"]) + "\n")
        fh.write(f"\n## Legislators with no committee found ({len(missing)})\n\n")
        for l in sorted(missing, key=lambda x: (x["chamber"], x["name"])):
            fh.write(f"- {l['name']} — {l['chamber']} district {l['district']} — slug `{l['slug']}`\n")
        adds = load_overrides()[0]
        official = {l["id"]: adds.get(l["slug"], set()) for l in legislators}
        fh.write("\n## Committees counted by name match only (not on the BOE candidate list) - spot check these\n\n")
        for lid, fids in sorted(raw_all["legislators"].items(), key=lambda kv: names.get(kv[0], "")):
            extra = [f for f in fids if f not in official.get(lid, set())]
            if extra:
                fh.write(f"- {names.get(lid, lid)}: " + "; ".join(f"{raw_all['committees'].get(f, {}).get('name', f)} ({f})" for f in extra) + "\n")
        fh.write("\n## All matches\n\n")
        for lid, fids in sorted(raw_all["legislators"].items(), key=lambda kv: names.get(kv[0], "")):
            fh.write(f"- {names.get(lid, lid)}: " + "; ".join(f"{raw_all['committees'].get(f, {}).get('name', f)} ({f})" for f in fids) + "\n")


def main():
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    legislators = [dict(r) for r in con.execute(
        "SELECT id, slug, name, given_name, family_name, chamber, district FROM legislators WHERE state='ny'")]
    raw_all = None
    try:
        if "--no-fetch" in sys.argv and os.path.exists(CACHE):
            with open(CACHE) as fh:
                saved = json.load(fh).get("overrides_sha")
            if saved == overrides_sha():
                raise RuntimeError("--no-fetch: reusing the saved copy")
            print("Hand-checked links changed since the saved copy; fetching again.", flush=True)
        raw_all = fetch()
        raw_all["overrides_sha"] = overrides_sha()
        os.makedirs(os.path.dirname(CACHE), exist_ok=True)
        with open(CACHE, "w") as fh:
            json.dump(raw_all, fh, separators=(",", ":"))
        write_review(raw_all, legislators)
    except Exception as e:  # keep the site building with the last good copy
        print(f"Money fetch failed ({e}); using the saved copy.", flush=True)
        if os.path.exists(CACHE):
            with open(CACHE) as fh:
                raw_all = json.load(fh)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    data = {"state": "ny", "cycle": (raw_all or {}).get("cycle", CYCLE), "fetched_at": (raw_all or {}).get("fetched_at"),
            "people": shape(raw_all, {l["id"] for l in legislators}) if raw_all else {}}
    with open(OUT, "w") as fh:
        json.dump(data, fh, separators=(",", ":"), ensure_ascii=False)
    print(f"Money: {len(data['people'])} New York legislators with campaign totals", flush=True)


if __name__ == "__main__":
    main()
