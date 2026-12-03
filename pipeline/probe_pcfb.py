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


def get(url, raw=False):
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "LawmakerLedger probe (lawmakerledger.com)"})
            with urllib.request.urlopen(req, timeout=60) as r:
                b = r.read()
                return b if raw else b.decode("utf-8", "ignore")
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

import io
import pdfplumber

rows = {}
for p in sorted(pages):
    blob = get(BASE + p, raw=True) or b""
    if not blob.startswith(b"%PDF"):
        print("not a pdf:", p, flush=True)
        continue
    with pdfplumber.open(io.BytesIO(blob)) as pdf:
        for pg in pdf.pages:
            for table in pg.extract_tables():
                for cells in table:
                    cells = [re.sub(r"\s+", " ", c or "").strip() for c in cells]
                    hit = next((i for i, c in enumerate(cells) if re.match(r"^\d{2,7}\s*-\s*\S", c)), None)
                    if hit is None or hit < 2 or len(cells) < hit + 2:
                        continue
                    fid, cname = [x.strip() for x in cells[hit].split("-", 1)]
                    rows[(fid, cells[hit + 1])] = {"office": cells[hit - 2], "district": cells[hit - 1], "filer_id": fid,
                                                   "committee": cname, "candidate": cells[hit + 1], "notice": BASE + p}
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
