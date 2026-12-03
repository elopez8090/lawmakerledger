"""One-off probe: what format are NY legislators' financial disclosure statements in?

1. Walks the ethics.ny.gov listing for Senate and Assembly filings and records every
   statement link (person + year).
2. Downloads a spread of ~24 statements (both chambers, old and new years) and records:
   is it a PDF, page count, how much machine-readable text each page has, and a short
   text sample. Nothing is published; output goes to reports/ny_probe/fds_*.
"""
import io
import json
import os
import random
import re
import time
import urllib.request

import pdfplumber

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "reports", "ny_probe")
BASE = "https://ethics.ny.gov"
LISTS = {"senate": "filter_term%3A1856", "assembly": "filter_term%3A1861"}


def get(url, raw=False):
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "LawmakerLedger research (lawmakerledger.com)"})
            with urllib.request.urlopen(req, timeout=90) as r:
                b = r.read()
                return (b, r.headers.get("Content-Type", "")) if raw else b.decode("utf-8", "ignore")
        except Exception as e:  # noqa
            print("retry", url, e, flush=True)
            time.sleep(5)
    return (b"", "") if raw else ""


YEARS = {2025: 2786, 2024: 2661, 2023: 2656, 2022: 2591, 2021: 2531, 2020: 2441, 2019: 2371,
         2018: 2241, 2017: 2216, 2016: 1886, 2015: 1881, 2014: 1876, 2013: 1871, 2012: 1866}
def page_links(doc):
    return set(re.findall(r'href="(/[a-z0-9][a-z0-9-]*)"', doc))


# navigation links appear on every listing page; statement links don't
nav = page_links(get(f"{BASE}/financial-disclosure-statements-elected-officials?f%5B0%5D={LISTS['senate']}&f%5B1%5D=filter_term%3A{YEARS[2012]}")) & \
      page_links(get(f"{BASE}/financial-disclosure-statements-elected-officials?f%5B0%5D={LISTS['assembly']}&f%5B1%5D=filter_term%3A{YEARS[2025]}"))
nav |= {"/financial-disclosure-statements-elected-officials"}
links = {}
for chamber, f in LISTS.items():
    for year, term in YEARS.items():
        for page in range(0, 30):
            doc = get(f"{BASE}/financial-disclosure-statements-elected-officials?f%5B0%5D={f}&f%5B1%5D=filter_term%3A{term}&page={page}")
            found = page_links(doc) - nav
            new = found - set(links)
            for u in new:
                links[u] = {"chamber": chamber, "year": year, "url": BASE + u}
            if not new:
                break
            time.sleep(0.3)
        print(chamber, year, "total so far:", len(links), flush=True)

by_year = {}
for v in links.values():
    by_year.setdefault(f'{v["chamber"]} {v["year"]}', 0)
    by_year[f'{v["chamber"]} {v["year"]}'] += 1

random.seed(7)
sample = []
for chamber in LISTS:
    for years in ([2012, 2013, 2014], [2016, 2017, 2018], [2020, 2021, 2022], [2023, 2024, 2025]):
        pool = [v for v in links.values() if v["chamber"] == chamber and v["year"] in years]
        sample += random.sample(pool, min(3, len(pool)))

results = []
for s in sample:
    blob, ctype = get(s["url"], raw=True)
    r = {**s, "content_type": ctype, "bytes": len(blob), "is_pdf": blob[:4] == b"%PDF"}
    if r["is_pdf"]:
        try:
            with pdfplumber.open(io.BytesIO(blob)) as pdf:
                texts = [(p.extract_text() or "") for p in pdf.pages]
                r["pages"] = len(texts)
                r["chars_per_page"] = [len(t) for t in texts]
                r["pages_with_text"] = sum(1 for t in texts if len(t.strip()) > 200)
                r["has_form_fields"] = bool(pdf.doc.catalog.get("AcroForm"))
                r["sample"] = re.sub(r"\s+", " ", " ".join(texts))[:600]
            from pypdf import PdfReader
            fields = PdfReader(io.BytesIO(blob)).get_fields() or {}
            filled = {k: str(v.get("/V")) for k, v in fields.items() if v.get("/V") not in (None, "", "/Off")}
            r["n_fields"] = len(fields)
            r["n_filled"] = len(filled)
            r["filled_sample"] = dict(list(filled.items())[:40])
        except Exception as e:  # noqa
            r["error"] = str(e)[:200]
    else:
        r["html_hint"] = re.findall(r'href="([^"]+\.pdf)"', blob.decode("utf-8", "ignore"))[:3]
    results.append(r)
    print(s["chamber"], s["year"], r.get("pages"), r.get("pages_with_text"), flush=True)
    time.sleep(0.5)

os.makedirs(OUT, exist_ok=True)
json.dump({"total_statements": len(links), "by_chamber_year": dict(sorted(by_year.items())), "sample": results},
          open(os.path.join(OUT, "fds_probe.json"), "w"), indent=1)
json.dump(sorted(links.values(), key=lambda v: (v["chamber"], v["year"], v["url"])),
          open(os.path.join(OUT, "fds_links.json"), "w"), indent=0)
