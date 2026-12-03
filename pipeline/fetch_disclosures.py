"""Links to New York legislators' annual financial disclosure statements.

Source: NYS Commission on Ethics and Lobbying in Government (ethics.ny.gov),
"Financial Disclosure Statements of Elected Officials", filtered by chamber and year.
Each listing shows chamber, year, the filer's name ("Last, First") and a link that opens
the official PDF. The statements themselves are mostly scanned paper forms, so we do NOT
read numbers out of them; we only link to each official copy.

Matching a statement to a legislator (never guessed):
  the statement name's last-name part must contain the legislator's full last name, AND
  the first-name part must contain their first name (or a listed nickname / full form).
  A statement matching more than one current legislator goes to the review report and is
  not shown. Fixes go in pipeline/overrides/ny_disclosures.csv
  (legislator_slug,url,action[add|remove],note).

Outputs: pipeline/cache/fds_ny.json (raw listing, committed; reused on code pushes or if
the site is down), site/src/data/disclosures/ny.json, reports/ny_disclosures_review.md
"""
import calendar
import csv
import html
import json
import os
import re
import sqlite3
import sys
import time
import urllib.request
from collections import defaultdict

from fetch_money import first_names, words  # same name rules as campaign money

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, "data", "ledger.sqlite")
CACHE = os.path.join(ROOT, "pipeline", "cache", "fds_ny.json")
OUT = os.path.join(ROOT, "site", "src", "data", "disclosures", "ny.json")
REVIEW = os.path.join(ROOT, "reports", "ny_disclosures_review.md")
OVERRIDES = os.path.join(ROOT, "pipeline", "overrides", "ny_disclosures.csv")

BASE = "https://ethics.ny.gov"
LIST = BASE + "/financial-disclosure-statements-elected-officials"
SOURCE_PAGE = LIST
CHAMBERS = {"upper": 1856, "lower": 1861}
# Year filter IDs used by the ethics.ny.gov listing. A new year needs one line here;
# the script also tries to discover unknown years from the page.
YEARS = {2025: 2786, 2024: 2661, 2023: 2656, 2022: 2591, 2021: 2531, 2020: 2441, 2019: 2371,
         2018: 2241, 2017: 2216, 2016: 1886, 2015: 1881, 2014: 1876, 2013: 1871, 2012: 1866}

TEASER = re.compile(
    r'webny-teaser-filter-terms">(?P<terms>.*?)</div>.*?webny-teaser-title">\s*<a href="(?P<href>/[^"]+)">(?P<name>.*?)</a>'
    r'(?:.*?class="description">(?P<desc>.*?)</div>\s*</div>)?', re.S)


def get(url):
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "LawmakerLedger (lawmakerledger.com)"})
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read().decode("utf-8", "ignore")
        except Exception as e:  # noqa
            print("  retry", url, e, flush=True)
            time.sleep(10 * (attempt + 1))
    raise RuntimeError(f"could not load {url}")


def clean(s):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", s or "")).split())


def discover_years(doc):
    found = {}
    for term, label in re.findall(r'f%5B1%5D=filter_term%3A(\d+)"[^>]*>(.*?)</a>', doc, re.S):
        m = re.search(r"\b(20\d\d)\b", clean(label))
        if m:
            found[int(m.group(1))] = int(term)
    return found


def fetch():
    rows = {}
    years = dict(YEARS)
    for chamber, cterm in CHAMBERS.items():
        first = get(f"{LIST}?f%5B0%5D=filter_term%3A{cterm}")
        years.update({y: t for y, t in discover_years(first).items() if y not in years})
        for year, yterm in sorted(years.items()):
            for page in range(0, 40):
                doc = get(f"{LIST}?f%5B0%5D=filter_term%3A{cterm}&f%5B1%5D=filter_term%3A{yterm}&page={page}")
                new = 0
                for m in TEASER.finditer(doc):
                    url = BASE + m.group("href")
                    if url in rows:
                        continue
                    terms = clean(m.group("terms"))
                    ty = re.search(r"\b(20\d\d)\b", terms)
                    rows[url] = {"url": url, "name": clean(m.group("name")), "chamber": chamber,
                                 "year": int(ty.group(1)) if ty else year, "label": clean(m.group("desc"))}
                    new += 1
                if not new:
                    break
                time.sleep(0.3)
        print(f"  {chamber}: {sum(1 for r in rows.values() if r['chamber'] == chamber)} statements", flush=True)
    if len(rows) < 1000:
        raise RuntimeError(f"only {len(rows)} statements found; the site layout may have changed")
    return {"fetched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "source": SOURCE_PAGE,
            "statements": sorted(rows.values(), key=lambda r: (r["name"], r["year"]))}


def split_name(name):
    """'Addabbo Jr., Joseph P.' -> ({'addabbo','jr'}, {'joseph','p'})"""
    last, _, first = name.partition(",")
    return words(last), words(first)


def load_overrides():
    adds, removes = defaultdict(set), defaultdict(set)
    if os.path.exists(OVERRIDES):
        with open(OVERRIDES) as fh:
            for row in csv.DictReader(r for r in fh if not r.startswith("#")):
                (adds if row["action"].strip() == "add" else removes)[row["legislator_slug"].strip()].add(row["url"].strip())
    return adds, removes


def match(legislators, statements):
    claims = defaultdict(list)
    for s in statements:
        last_w, first_w = split_name(s["name"])
        if not last_w or not first_w:
            continue
        for leg in legislators:
            fam = words(leg["family_name"] or leg["name"].split()[-1])
            if fam and fam <= last_w and first_names(leg["given_name"] or leg["name"]) & first_w:
                claims[s["url"]].append(leg["id"])
    by_leg, review = defaultdict(list), []
    by_url = {s["url"]: s for s in statements}
    for url, ids in claims.items():
        if len(ids) == 1:
            by_leg[ids[0]].append(by_url[url])
        else:
            review.append((by_url[url], ids))
    adds, removes = load_overrides()
    slug_id = {l["slug"]: l["id"] for l in legislators}
    for slug, urls in adds.items():
        for u in urls:
            if slug in slug_id and u in by_url and by_url[u] not in by_leg[slug_id[slug]]:
                by_leg[slug_id[slug]].append(by_url[u])
    for slug, urls in removes.items():
        if slug in slug_id:
            by_leg[slug_id[slug]] = [s for s in by_leg[slug_id[slug]] if s["url"] not in urls]
    return by_leg, review


def main():
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    legislators = [dict(r) for r in con.execute(
        "SELECT id, slug, name, given_name, family_name, chamber, district FROM legislators WHERE state='ny'")]
    raw = None
    try:
        if os.path.exists(CACHE):
            age_days = (time.time() - calendar.timegm(time.strptime(json.load(open(CACHE))["fetched_at"], "%Y-%m-%dT%H:%M:%SZ"))) / 86400
            if "--no-fetch" in sys.argv or ("--force" not in sys.argv and age_days < 7):
                raise RuntimeError(f"saved copy is {age_days:.1f} days old; statements are filed once a year")
        raw = fetch()
        os.makedirs(os.path.dirname(CACHE), exist_ok=True)
        json.dump(raw, open(CACHE, "w"), indent=0, ensure_ascii=False)
    except Exception as e:  # keep the site building with the last good copy
        print(f"Disclosures fetch skipped ({e}); using the saved copy.", flush=True)
        if os.path.exists(CACHE):
            raw = json.load(open(CACHE))
    if not raw:
        print("No disclosure data available.", flush=True)
        return
    by_leg, review = match(legislators, raw["statements"])
    people = {}
    for lid, items in by_leg.items():
        items = sorted(items, key=lambda s: (-s["year"], s["url"]))
        people[lid] = [{"year": s["year"], "url": s["url"], "chamber": s["chamber"],
                        "amended": "amend" in (s["name"] + " " + s["label"]).lower()} for s in items]
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump({"state": "ny", "source": raw["source"], "fetched_at": raw["fetched_at"], "people": people},
              open(OUT, "w"), separators=(",", ":"), ensure_ascii=False)

    names = {l["id"]: f'{l["name"]} ({l["chamber"]} {l["district"]}, `{l["slug"]}`)' for l in legislators}
    os.makedirs(os.path.dirname(REVIEW), exist_ok=True)
    with open(REVIEW, "w") as fh:
        fh.write(f"# New York financial disclosure links review ({raw['fetched_at'][:10]})\n\n")
        fh.write("Fixes go in pipeline/overrides/ny_disclosures.csv (legislator_slug,url,action[add|remove],note).\n\n")
        fh.write(f"## Statements matching more than one legislator - not shown ({len(review)})\n\n")
        for s, ids in review:
            fh.write(f"- {s['year']} {s['name']} {s['url']}: " + "; ".join(names[i] for i in ids) + "\n")
        none = [l for l in legislators if l["id"] not in people]
        fh.write(f"\n## Legislators with no statements found ({len(none)})\n\n")
        for l in sorted(none, key=lambda x: x["name"]):
            fh.write(f"- {names[l['id']]}\n")
        fh.write("\n## Matches (statement names as filed, for spot checks)\n\n")
        for lid, items in sorted(people.items(), key=lambda kv: names[kv[0]]):
            filed = sorted({next(s["name"] for s in raw["statements"] if s["url"] == i["url"]) for i in items})
            fh.write(f"- {names[lid]}: {len(items)} statements, {min(i['year'] for i in items)}-{max(i['year'] for i in items)}; filed as: {' / '.join(filed)}\n")
    print(f"Disclosures: {len(raw['statements'])} statements; {len(people)} of {len(legislators)} NY legislators linked; "
          f"{len(review)} ambiguous", flush=True)


if __name__ == "__main__":
    main()
