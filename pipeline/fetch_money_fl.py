"""Campaign money for Florida legislators (aggregates only; individual donors are never named).

Source: Florida Division of Elections campaign finance database
(https://dos.elections.myflorida.com/campaign-finance/contributions/), candidate search with
"tab delimited" output. Each row: candidate account label ("Arrington, Kristen (DEM)(STS)"),
date, amount, payment type, contributor name, address, city/state/zip, occupation.

Scope: contributions dated in the cycle (CYCLE years) to the legislator's own candidate
account for their CURRENT office and district (State Senator / State Representative).
Political committees a legislator may control are NOT counted: the state data does not
link them to the candidate.

Matching (never guessed): search by office + district + last name; keep rows whose account
label has the legislator's last name AND first name (or nickname). If more than one
distinct account label matches, nothing is shown and the case goes to the review report.

Donor policy: Florida's data does not say whether a contributor is a person or an
organization. We name a contributor only when the filed name contains an explicit
organization marker (Inc., LLC, PAC, union, association, committee...). Everyone else is
counted only in totals. Addresses are never published.

Outputs: site/src/data/money/fl.json, pipeline/cache/money_fl.json (aggregates per
legislator), reports/fl_money_review.md
"""
import calendar
import csv
import io
import json
import os
import re
import sqlite3
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
from collections import defaultdict

from fetch_money import first_names, words

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, "data", "ledger.sqlite")
CACHE = os.path.join(ROOT, "pipeline", "cache", "money_fl.json")
OUT = os.path.join(ROOT, "site", "src", "data", "money", "fl.json")
REVIEW = os.path.join(ROOT, "reports", "fl_money_review.md")
OVERRIDES = os.path.join(ROOT, "pipeline", "overrides", "fl_money.csv")   # legislator_slug,account_label,action,note

URL = "https://dos.elections.myflorida.com/cgi-bin/contrib.exe"
SOURCE_PAGE = "https://dos.elections.myflorida.com/campaign-finance/contributions/"
CYCLE = {"label": "2026 election cycle", "years": [2025, 2026]}
OFFICE = {"upper": "STS", "lower": "STR"}
REFRESH_DAYS = 1

# Unmistakable organization words: enough on their own.
STRONG = re.compile(r"\b(INC|INCORPORATED|LLC|L\.L\.C|LLP|CORP|CORPORATION|COMPANY|PAC|ASSOCIATION|ASSN|UNION|"
                    r"FOUNDATION|HOLDINGS|COMMITTEE|AFL-CIO|COPE)\b|\bPOLITICAL COMMITTEE\b|\bFRIENDS OF\b|\bFOR FLORIDA\b", re.I)
# Weaker words: only count when the name has 3+ words (so "BANK JOHN" or "GROUP SARAH" stay private).
WEAK = re.compile(r"\b(COUNCIL|FEDERATION|PARTY|PARTNERS|PARTNERSHIP|GROUP|ENTERPRISES|FUND|COALITION|ALLIANCE|"
                  r"SOCIETY|CLUB|INSTITUTE|NETWORK|BANK|INSURANCE|HOSPITAL|SYSTEMS|SERVICES|INDUSTRIES|"
                  r"TECHNOLOGIES|MANAGEMENT|CONSULTING|PROPERTIES|DEVELOPMENT|INVESTMENTS|VENTURES|FARMS|LOCAL)\b", re.I)
ORG_OCCUPATIONS = {"POLITICAL ORG.", "POLITICAL ORG", "POLITICAL ORGANIZATION", "POLITICAL COMMITTEE", "LABOR UNION"}


def is_org(name, occupation=""):
    """True only when the filed name (or the filed occupation 'POLITICAL ORG.'/'LABOR UNION')
    clearly marks an organization. Anything else is treated as a person and never named."""
    n = " ".join(name.split())
    if not n:
        return False
    if STRONG.search(n):
        return True
    if (occupation or "").strip().upper() in ORG_OCCUPATIONS:
        return True
    return len(n.split()) >= 3 and bool(WEAK.search(n))


def org_kind(name):
    n = name.upper()
    if re.search(r"\b(PAC|POLITICAL|COMMITTEE|FRIENDS OF|FOR FLORIDA|FLORIDIANS FOR|CITIZENS FOR|PARTY)\b", n):
        return "political", "Political committees and parties"
    if re.search(r"\b(UNION|LOCAL|FEDERATION|COUNCIL)\b", n):
        return "unions", "Unions"
    if re.search(r"\b(ASSOCIATION|ASSN|ASSOC|SOCIETY|ALLIANCE|COALITION|INSTITUTE|FOUNDATION|CLUB)\b", n):
        return "associations", "Associations"
    return "businesses", "Businesses"


def query(last, office, district, date_from, date_to):
    body = urllib.parse.urlencode({
        "election": "All", "search_on": "1", "CanFName": "", "CanLName": last, "CanNameSrch": "2",
        "office": office, "cdistrict": str(district), "cgroup": "", "party": "All", "ComName": "", "ComNameSrch": "2",
        "committee": "All", "cfname": "", "clname": "", "namesearch": "2", "ccity": "", "cstate": "", "czipcode": "",
        "coccupation": "", "cdollar_minimum": "", "cdollar_maximum": "", "rowlimit": "", "csort1": "DAT", "csort2": "CAN",
        "cdatefrom": date_from, "cdateto": date_to, "queryformat": "2", "Submit": "Submit"}).encode()
    for attempt in range(4):
        try:
            req = urllib.request.Request(URL, data=body, headers={"User-Agent": "LawmakerLedger (lawmakerledger.com)"})
            with urllib.request.urlopen(req, timeout=180) as r:
                text = r.read().decode("latin-1")
            return list(csv.DictReader(io.StringIO(text.replace("\r", "")), delimiter="\t"))
        except Exception as e:  # noqa
            print("  retry", last, e, flush=True)
            time.sleep(10 * (attempt + 1))
    raise RuntimeError(f"query failed for {last}")


def label_name(label):
    """'Arrington, Kristen  (DEM)(STS)' -> ({'arrington'}, {'kristen'})"""
    core = re.sub(r"\(.*", "", label).strip()
    last, _, first = core.partition(",")
    return words(last), words(first)


def load_overrides():
    adds, removes = defaultdict(set), defaultdict(set)
    if os.path.exists(OVERRIDES):
        with open(OVERRIDES) as fh:
            for row in csv.DictReader(r for r in fh if not r.startswith("#")):
                (adds if row["action"].strip() == "add" else removes)[row["legislator_slug"].strip()].add(row["account_label"].strip())
    return adds, removes


def aggregate(rows):
    total = count = 0
    loans = inkind = 0.0
    groups = defaultdict(float)
    bands = {"Under $100": 0.0, "$100–249": 0.0, "$250–499": 0.0, "$500–999": 0.0, "$1,000 or more": 0.0}
    instate = known_state = 0.0
    orgs = defaultdict(lambda: {"amt": 0.0, "n": 0})
    for r in rows:
        try:
            amt = float((r.get("Amount") or "0").replace(",", ""))
        except ValueError:
            continue
        typ = (r.get("Typ") or "").strip().upper()
        if typ == "LOA":                      # loans are not contributions
            loans += amt
            continue
        total += amt
        count += 1
        if typ == "INK":
            inkind += amt
        name = " ".join((r.get("Contributor Name") or "").split())
        if is_org(name, r.get("Occupation") or ""):
            key, label = org_kind(name)
            groups[(key, label)] += amt
            o = orgs[name.title()]
            o["amt"] += amt
            o["n"] += 1
            o["type"] = label
        else:
            groups[("others", "All other contributors")] += amt
            b = ("Under $100" if amt < 100 else "$100–249" if amt < 250 else "$250–499" if amt < 500
                 else "$500–999" if amt < 1000 else "$1,000 or more")
            bands[b] += amt
        m = re.search(r",\s*([A-Z]{2})\s+\d{5}", (r.get("City State Zip") or "").upper())
        if m:
            known_state += amt
            if m.group(1) == "FL":
                instate += amt
    gl = [{"key": k, "label": lab, "amt": round(v, 2), "pct": round(100 * v / total, 1) if total else 0}
          for (k, lab), v in sorted(groups.items(), key=lambda kv: -kv[1])]
    top = sorted(({"name": n, "type": o["type"], "amt": round(o["amt"], 2), "n": o["n"]} for n, o in orgs.items()),
                 key=lambda o: -o["amt"])[:10]
    return {"total": round(total, 2), "count": count, "loans": round(loans, 2), "inkind": round(inkind, 2),
            "groups": gl, "bands": [{"label": k, "amt": round(v, 2)} for k, v in bands.items()],
            "in_state_pct": round(100 * instate / known_state, 1) if known_state else None, "top_orgs": top}


def plain(s):
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()


def legal_first_names(legislators):
    """First/middle names each legislator files under with the Commission on Ethics
    (member list saved in pipeline/cache/fds_fl.json), e.g. Shev Jones -> Shevrin.
    Uses the same matching as the disclosures page, so it is an official record of the same person."""
    path = os.path.join(ROOT, "pipeline", "cache", "fds_fl.json")
    out = defaultdict(set)
    if not os.path.exists(path):
        return out
    from fetch_disclosures_fl import match
    roster = json.load(open(path)).get("roster") or {}
    by_leg, _ = match(legislators, roster)
    for lid, uids in by_leg.items():
        for uid in uids:
            m = roster.get(str(uid)) or {}
            out[lid] |= {w for w in words(plain(m.get("first", "") + " " + m.get("middle", ""))) if len(w) > 1}  # no initials
    return out


def fetch(legislators):
    date_from = f"01/01/{CYCLE['years'][0]}"
    date_to = f"12/31/{CYCLE['years'][-1]}"
    adds, removes = load_overrides()
    legal = legal_first_names(legislators)
    people, review = {}, []
    for leg in legislators:
        fam = leg["family_name"] or leg["name"].split()[-1]
        search = re.split(r"[\s\-]+", plain(fam).strip())[0]
        rows = query(search, OFFICE[leg["chamber"]], leg["district"], date_from, date_to)
        labels = defaultdict(list)
        for r in rows:
            labels[(r.get("Candidate/Committee") or "").strip()].append(r)
        fam_w = words(plain(fam))
        given = plain(leg["given_name"] or leg["name"])
        fn = first_names(given) | words(given) | legal.get(leg["id"], set())
        good = [lab for lab in labels if fam_w <= label_name(plain(lab))[0] and fn & label_name(plain(lab))[1]]
        good = [lab for lab in good if lab not in removes.get(leg["slug"], set())]
        good += [lab for lab in adds.get(leg["slug"], set()) if lab in labels and lab not in good]
        # The same account sometimes appears under two spellings ("Franklin, Gallop P." / "Franklin,
        # Gallop P"). They are combined only when every matching label has the same party and office.
        tails = {re.search(r"(\([A-Z]+\)\([A-Z]+\))\s*$", lab).group(1) if re.search(r"(\([A-Z]+\)\([A-Z]+\))\s*$", lab) else lab for lab in good}
        if good and (len(good) == 1 or len(tails) == 1):
            rows_all = [r for lab in good for r in labels[lab]]
            agg = aggregate(rows_all)
            agg["accounts"] = [{"name": " / ".join(sorted(good)), "office": OFFICE[leg["chamber"]], "district": leg["district"]}]
            people[leg["id"]] = agg
        elif len(good) > 1:
            review.append({"slug": leg["slug"], "name": leg["name"], "why": "more than one matching account", "labels": good})
        else:
            review.append({"slug": leg["slug"], "name": leg["name"], "why": "no matching account with contributions in the cycle",
                           "labels": sorted(labels)[:6]})
        time.sleep(1.0)
    return {"fetched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "people": people, "review": review}


def main():
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    legislators = [dict(r) for r in con.execute(
        "SELECT id, slug, name, given_name, family_name, chamber, district FROM legislators WHERE state='fl'")]
    raw = json.load(open(CACHE)) if os.path.exists(CACHE) else None
    try:
        if "--no-fetch" in sys.argv:
            raise RuntimeError("--no-fetch")
        if raw and "--force" not in sys.argv:
            age = (time.time() - calendar.timegm(time.strptime(raw["fetched_at"], "%Y-%m-%dT%H:%M:%SZ"))) / 86400
            if age < REFRESH_DAYS:
                raise RuntimeError(f"saved copy is {age:.1f} days old")
        new = fetch(legislators)
        if raw and len(new["people"]) < 0.8 * len(raw["people"]):
            raise RuntimeError(f"only {len(new['people'])} legislators found (was {len(raw['people'])}); keeping the saved copy")
        raw = new
        os.makedirs(os.path.dirname(CACHE), exist_ok=True)
        json.dump(raw, open(CACHE, "w"), separators=(",", ":"))
    except Exception as e:  # noqa
        print(f"Florida money fetch skipped ({e}); using the saved copy.", flush=True)
    if not raw:
        print("No Florida money data available.", flush=True)
        return
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump({"state": "fl", "cycle": CYCLE, "fetched_at": raw["fetched_at"], "source": SOURCE_PAGE,
               "people": raw["people"]}, open(OUT, "w"), separators=(",", ":"))
    with open(REVIEW, "w") as fh:
        fh.write(f"# Florida campaign money review ({raw['fetched_at'][:10]})\n\n")
        fh.write("Fixes: pipeline/overrides/fl_money.csv (legislator_slug,account_label,action[add|remove],note).\n\n")
        fh.write(f"## Not shown ({len(raw['review'])})\n\n")
        for r in raw["review"]:
            fh.write(f"- {r['name']} (`{r['slug']}`): {r['why']}; accounts seen: {', '.join(r['labels']) or 'none'}\n")
        fh.write("\n## Totals (spot-check on the Division of Elections site)\n\n")
        names = {l["id"]: l["name"] for l in legislators}
        for lid, p in sorted(raw["people"].items(), key=lambda kv: names.get(kv[0], "")):
            fh.write(f"- {names.get(lid, lid)}: ${p['total']:,.2f} from {p['count']} contributions; account {p['accounts'][0]['name']}\n")
    print(f"Florida money: {len(raw['people'])} of {len(legislators)} legislators with totals; {len(raw['review'])} for review", flush=True)


if __name__ == "__main__":
    main()
