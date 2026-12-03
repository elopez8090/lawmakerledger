"""One-off probe: official candidate -> committee links from the NYS Public Campaign Finance
Board's public matching-funds payment notices (pcfb.ny.gov). Each notice lists office,
district, "filer ID-committee name" and candidate name.

Output: reports/ny_probe/pcfb_links.json  (unique rows) and pcfb_links_for_legislators.csv
(rows whose office + district match a current NY legislator; a person checks the names).
"""
import csv
import html
import json
import os
import re
import sqlite3
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "reports", "ny_probe")
BASE = "https://pcfb.ny.gov"


def get(url):
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "LawmakerLedger probe (lawmakerledger.com)"})
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read().decode("utf-8", "ignore")
        except Exception as e:  # noqa
            print("retry", url, e, flush=True)
            time.sleep(5)
    return ""


def text(cell):
    return html.unescape(re.sub(r"<[^>]+>", " ", cell)).replace("\xa0", " ").strip()


pages = set()
for page in range(0, 8):
    listing = get(f"{BASE}/public-funds-payments-0?page={page}")
    found = set(re.findall(r'href="(/[a-z0-9-]*public-matching-funds-distribution[a-z0-9-]*)"', listing))
    if not found - pages and page > 0:
        break
    pages |= found
print(len(pages), "payment notices", flush=True)

rows = {}
for p in sorted(pages):
    doc = get(BASE + p)
    if not os.path.exists(os.path.join(OUT, "pcfb_sample.html")):
        os.makedirs(OUT, exist_ok=True)
        open(os.path.join(OUT, "pcfb_sample.html"), "w").write(doc)
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", doc, re.S):
        cells = [text(c) for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, re.S)]
        if len(cells) < 4 or not re.match(r"\d+\s*-", cells[2] or ""):
            continue
        fid, cname = [x.strip() for x in cells[2].split("-", 1)]
        key = (fid, cells[3])
        rows[key] = {"office": cells[0], "district": cells[1], "filer_id": fid, "committee": cname,
                     "candidate": cells[3], "notice": BASE + p}
    time.sleep(0.5)
print(len(rows), "unique candidate-committee rows", flush=True)
os.makedirs(OUT, exist_ok=True)
json.dump(sorted(rows.values(), key=lambda r: (r["office"], r["district"])), open(os.path.join(OUT, "pcfb_links.json"), "w"), indent=1)

con = sqlite3.connect(os.path.join(ROOT, "data", "ledger.sqlite"))
office = {"upper": "State Senator", "lower": "Member of Assembly"}
with open(os.path.join(OUT, "pcfb_links_for_legislators.csv"), "w", newline="") as fh:
    w = csv.writer(fh)
    w.writerow(["legislator_slug", "legislator_name", "pcfb_candidate", "filer_id", "committee", "office", "district", "notice"])
    for slug, name, chamber, district in con.execute("SELECT slug,name,chamber,district FROM legislators WHERE state='ny'"):
        for r in rows.values():
            if r["office"] == office[chamber] and r["district"].lstrip("0") == str(district):
                w.writerow([slug, name, r["candidate"], r["filer_id"], r["committee"], r["office"], r["district"], r["notice"]])
