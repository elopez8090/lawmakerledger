"""Florida legislators' financial disclosures (Form 6, Full and Public Disclosure of Financial Interests).

Source: Florida Commission on Ethics, Electronic Financial Disclosure Management System (EFDMS),
public search at https://disclosure.floridaethics.gov (no login). Legislators file Form 6 each
year by July 1 for the previous calendar year. E-filed forms (form year 2022 onward) are
generated PDFs with real text, so a few figures can be read exactly; older years may be scans.

What we publish per legislator:
  - a link to every filing (year, form type),
  - for e-filed Form 6: the net worth exactly as stated in the form's fixed sentence ("My Net
    Worth as of December 31, 2025 was $ 623,135.56").
  (Sums of listed assets and debts are computed for review only: filers' own totals often differ.)
What we never publish: asset descriptions, creditor names or any address (forms include home
addresses), income source details.

Matching (never guessed): the Ethics Commission lists each member under the organization
"Senate" or "House Of Representatives" with sub-organization "Elected Constitutional Officer".
A filer is matched to a current legislator in the same chamber when the filer's last name
contains the legislator's full last name and the first/middle names contain the legislator's
first name or nickname, and exactly one legislator matches. Fixes:
pipeline/overrides/fl_disclosures.csv (legislator_slug,filer_user_id,action[add|remove],note).

Outputs: site/src/data/disclosures/fl.json, pipeline/cache/fds_fl.json (parsed filings, keyed by
filing id; committed, so each PDF is read once), reports/fl_disclosures_review.md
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
import urllib.parse
import urllib.request
from collections import defaultdict

from fetch_money import first_names, words

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, "data", "ledger.sqlite")
CACHE = os.path.join(ROOT, "pipeline", "cache", "fds_fl.json")
OUT = os.path.join(ROOT, "site", "src", "data", "disclosures", "fl.json")
REVIEW = os.path.join(ROOT, "reports", "fl_disclosures_review.md")
OVERRIDES = os.path.join(ROOT, "pipeline", "overrides", "fl_disclosures.csv")

BASE = "https://disclosure.floridaethics.gov"
SOURCE_PAGE = BASE + "/PublicSearch/Filings"
ORGS = {"upper": "Senate", "lower": "House Of Representatives"}
MEMBER_SUBORG = "Elected Constitutional Officer"
REFRESH_DAYS = 7
MONEY = r"\$\s*\(?(-?[\d,]+(?:\.\d{1,2})?)\)?"


def get(url, raw=False):
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "LawmakerLedger (lawmakerledger.com)",
                                                       "Accept": "application/json, */*"})
            with urllib.request.urlopen(req, timeout=120) as r:
                b = r.read()
                return b if raw else json.loads(b)
        except Exception as e:  # noqa
            print("  retry", url[:110], e, flush=True)
            time.sleep(8 * (attempt + 1))
    raise RuntimeError(f"could not load {url}")


def api(path, **params):
    return get(f"{BASE}/api/{path}?{urllib.parse.urlencode(params)}")


def org_id(year, name):
    rows = api("Organization/GetOrganizationAutocompleteSuggestionsForPublicSearch", formYear=year, organizationName=name)
    exact = [o for o in rows if o["organizationName"].strip().lower() == name.lower() and o.get("organizationTypeName") == "State"]
    return exact[0]["organizationId"] if len(exact) == 1 else None


def members(year, chamber):
    oid = org_id(year, ORGS[chamber])
    if not oid:
        return []
    out, page = [], 1
    while True:
        r = api("PublicFiling/SearchPublicFilers", pageSize=500, pageNumber=page, sortColumn="fullName", sortDirection="ASC",
                filterByLastName="", filterByOrganizationId=oid, filterByIsNonFilers="false", isExportExcel="false")
        rows = r.get("data", [])
        for f in rows:
            orgs = [o.get("fullOrganizationName", "") for o in f.get("fullOrganizations", [])]
            if f"{ORGS[chamber]} - {MEMBER_SUBORG}".lower() in (o.lower() for o in orgs):
                uids = {fl.get("filerUserId") for fl in f.get("fillings", []) if fl.get("filerUserId")}
                out.append({"first": f.get("firstName") or "", "middle": f.get("middleName") or "",
                            "last": f.get("lastName") or "", "full": f.get("fullName") or "",
                            "title": f.get("tiltle") or "", "user_ids": sorted(uids), "year": year})
        if len(rows) < 500:
            break
        page += 1
        time.sleep(0.5)
    return out


def history(user_id):
    r = api("PublicFiling/SearchFilingHistory", pageSize=50, pageNumber=1, sortColumn="formYear", sortDirection="DESC", userId=user_id)
    out = []
    for row in r.get("data", []):
        for fl in row.get("fillings") or []:
            if not fl.get("filingId"):
                continue
            out.append({"filing_id": fl["filingId"], "year": fl.get("formYear"), "form": str(fl.get("formTypeCode") or ""),
                        "submitted": (fl.get("submissionDate") or "")[:10], "scanned": bool(fl.get("isScannedForm")),
                        "url": fl.get("printUrl") or fl.get("scannedFormUrl")})
    return out


def num(s):
    s = s.replace(",", "")
    try:
        return round(float(s), 2)
    except ValueError:
        return None


def section(text, start, ends):
    i = text.find(start)
    if i < 0:
        return None
    j = min([k for k in (text.find(e, i + len(start)) for e in ends) if k > 0] or [len(text)])
    return text[i + len(start):j]


def amounts(block):
    if block is None:
        return None
    vals = []
    for line in block.splitlines():
        if line.startswith(("Printed from the Florida EFDMS", "Filed with COE")) or "Form 6 - Full and Public" in line:
            continue
        for m in re.finditer(MONEY + r"\s*$", line.strip()):
            v = num(m.group(1))
            if v is not None:
                vals.append(v)
    return vals


def parse_form6(text):
    """Read only figures stated in fixed sentences or in clearly bounded sections."""
    out = {}
    m = re.search(r"My Net Worth as of ([A-Za-z]+ \d{1,2}, \d{4}) was " + MONEY, text)
    if m:
        out["net_worth"] = num(m.group(2))
        out["net_worth_date"] = m.group(1)
        out["net_worth_text"] = m.group(0)
    m = re.search(r"aggregate value of my household goods and personal effects? is " + MONEY, text)
    if m:
        out["household"] = num(m.group(1))
    a = amounts(section(text, "ASSETS INDIVIDUALLY VALUED AT OVER $1,000:", ["Liabilities\n", "LIABILITIES IN EXCESS"]))
    if a is not None:
        out["assets_itemized"] = round(sum(a), 2)
        out["assets_count"] = len(a)
    li = amounts(section(text, "LIABILITIES IN EXCESS OF $1,000:", ["JOINT AND SEVERAL LIABILITIES", "Income\n"]))
    if li is not None:
        out["liabilities"] = round(sum(li), 2)
        out["liabilities_count"] = len(li)
    js = amounts(section(text, "JOINT AND SEVERAL LIABILITIES NOT REPORTED ABOVE:", ["Income\n", "PRIMARY SOURCES"]))
    if js is not None:
        out["joint_liabilities"] = round(sum(js), 2)
    out["tax_return_attached"] = bool(re.search(r"þ\s*\n?\s*I elect to file a copy of my \d{4} federal income tax return", text))
    return out


def read_pdf(filing_id):
    import pdfplumber
    blob = get(f"{BASE}/api/Report/RenderPdf/{filing_id}/False", raw=True)
    if blob[:4] != b"%PDF":
        return None
    with pdfplumber.open(io.BytesIO(blob)) as pdf:
        return "\n".join((p.extract_text() or "") for p in pdf.pages)


def load_overrides():
    adds, removes = defaultdict(set), defaultdict(set)
    if os.path.exists(OVERRIDES):
        with open(OVERRIDES) as fh:
            for row in csv.DictReader(r for r in fh if not r.startswith("#")):
                (adds if row["action"].strip() == "add" else removes)[row["legislator_slug"].strip()].add(int(row["filer_user_id"]))
    return adds, removes


def fetch(cache, legislators):
    parsed = cache.get("parsed", {})
    roster = {}
    for year in range(time.gmtime().tm_year - 1, 2021, -1):
        for chamber in ORGS:
            try:
                for m in members(year, chamber):
                    for uid in m["user_ids"]:
                        roster.setdefault(uid, {**m, "chamber": chamber, "years": []})["years"].append(year)
            except Exception as e:  # noqa
                print(f"  roster {year} {chamber} failed: {e}", flush=True)
            time.sleep(0.5)
    print(f"  {len(roster)} member filer accounts found", flush=True)
    if len(roster) < 120:
        raise RuntimeError("too few members found; the site may have changed")

    by_leg, review = match(legislators, roster)
    filings = {}
    for lid, uids in by_leg.items():
        hist = []
        for uid in uids:
            hist += history(uid)
            time.sleep(0.4)
        filings[lid] = hist
        for f in hist:
            key = str(f["filing_id"])
            if f["form"].startswith("6") and not f["scanned"] and key not in parsed:
                try:
                    text = read_pdf(f["filing_id"])
                    parsed[key] = parse_form6(text) if text else {}
                except Exception as e:  # noqa
                    print(f"  could not read filing {key}: {e}", flush=True)
                time.sleep(0.6)
                if len(parsed) % 50 == 0:            # save progress: each PDF is read only once
                    cache["parsed"] = parsed
                    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
                    json.dump(cache, open(CACHE, "w"), separators=(",", ":"))
    return {"fetched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "roster": roster,
            "filings": filings, "parsed": parsed, "review": review,
            "surname_only": getattr(match, "surname_only", {})}


def match(legislators, roster):
    """Rule A: last name + first name/nickname, same chamber, one legislator.
    Rule B (closed member list, so safe): if rule A finds nothing for a legislator, accept the one
    member account in the same chamber whose last name matches theirs (all words of the shorter
    name contained in the longer), when exactly one such account exists and no other legislator
    claims it. Rule B matches are listed in the review report ("matched by last name only")."""
    claims = defaultdict(set)
    for uid, m in roster.items():
        last_w = words(m["last"])
        first_w = words(m["first"] + " " + m["middle"])
        for leg in legislators:
            if leg["chamber"] != m["chamber"]:
                continue
            fam = words(leg["family_name"] or leg["name"].split()[-1])
            if fam and fam <= last_w and first_names(leg["given_name"] or leg["name"]) & first_w:
                claims[uid].add(leg["id"])
    claimed = {lid for ids in claims.values() for lid in ids}
    surname_only = {}
    for leg in legislators:
        if leg["id"] in claimed:
            continue
        fam = words(leg["family_name"] or leg["name"].split()[-1])
        cands = [uid for uid, m in roster.items() if m["chamber"] == leg["chamber"] and uid not in claims
                 and fam and (fam <= words(m["last"]) or (words(m["last"]) and words(m["last"]) <= fam))]
        others = [l for l in legislators if l["id"] != leg["id"] and l["chamber"] == leg["chamber"]
                  and fam & words(l["family_name"] or l["name"].split()[-1])]
        if len(cands) == 1 and not others:
            claims[cands[0]].add(leg["id"])
            surname_only[leg["id"]] = cands[0]
    by_leg, review = defaultdict(list), []
    for uid, ids in claims.items():
        if len(ids) == 1:
            by_leg[next(iter(ids))].append(int(uid))
        else:
            review.append({"user_id": uid, "name": roster[uid]["full"], "legislators": sorted(ids)})
    adds, removes = load_overrides()
    slug_id = {l["slug"]: l["id"] for l in legislators}
    for slug, uids in adds.items():
        if slug in slug_id:
            by_leg[slug_id[slug]] = sorted(set(by_leg[slug_id[slug]]) | uids)
    for slug, uids in removes.items():
        if slug in slug_id:
            by_leg[slug_id[slug]] = [u for u in by_leg[slug_id[slug]] if u not in uids]
    match.surname_only = {lid: roster[uid]["full"] for lid, uid in surname_only.items()}
    return {k: v for k, v in by_leg.items() if v}, review


def main():
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    legislators = [dict(r) for r in con.execute(
        "SELECT id, slug, name, given_name, family_name, chamber, district FROM legislators WHERE state='fl'")]
    cache = json.load(open(CACHE)) if os.path.exists(CACHE) else {}
    raw = cache if cache.get("filings") else None
    try:
        if "--no-fetch" in sys.argv and not raw:
            raise RuntimeError("--no-fetch and no saved copy yet")
        if raw:
            age = (time.time() - calendar.timegm(time.strptime(raw["fetched_at"], "%Y-%m-%dT%H:%M:%SZ"))) / 86400
            if "--no-fetch" in sys.argv or ("--force" not in sys.argv and age < REFRESH_DAYS):
                raise RuntimeError(f"saved copy is {age:.1f} days old")
        raw = fetch(cache, legislators)
        os.makedirs(os.path.dirname(CACHE), exist_ok=True)
        # roster/filings can be rebuilt; the parsed figures are the expensive part
        json.dump(raw, open(CACHE, "w"), separators=(",", ":"), ensure_ascii=False)
    except Exception as e:  # noqa
        print(f"Florida disclosures fetch skipped ({e}); using the saved copy.", flush=True)
    if not raw:
        print("No Florida disclosure data available.", flush=True)
        return

    people = {}
    for lid, hist in raw["filings"].items():
        items = []
        for f in sorted(hist, key=lambda f: (-(f["year"] or 0), f["form"], -f["filing_id"])):
            p = raw["parsed"].get(str(f["filing_id"]), {}) if f["form"].startswith("6") else {}
            item = {"year": f["year"], "form": f["form"], "url": f["url"] or f"{BASE}/Report/PrintForm/?filingId={f['filing_id']}",
                    "amended": f["form"].upper().endswith("X"), "final": f["form"].upper().endswith("F"),
                    "scanned": f["scanned"], "submitted": f["submitted"]}
            # Publish only the net worth exactly as the filer stated it. Asset/debt sums are kept in the
            # cache for review but not shown: filers' own arithmetic often differs from those sums.
            for k in ("net_worth", "net_worth_date"):
                if k in p:
                    item[k] = p[k]
            items.append(item)
        if items:
            people[lid] = items
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump({"state": "fl", "source": SOURCE_PAGE, "fetched_at": raw["fetched_at"], "people": people,
               "figures": True}, open(OUT, "w"), separators=(",", ":"), ensure_ascii=False)

    names = {l["id"]: f'{l["name"]} ({l["chamber"]} {l["district"]}, `{l["slug"]}`)' for l in legislators}
    with open(REVIEW, "w") as fh:
        fh.write(f"# Florida financial disclosure review ({raw['fetched_at'][:10]})\n\n")
        fh.write("Fixes: pipeline/overrides/fl_disclosures.csv (legislator_slug,filer_user_id,action,note).\n\n")
        fh.write(f"## Filer accounts matching more than one legislator - not shown ({len(raw['review'])})\n\n")
        for r in raw["review"]:
            fh.write(f"- {r['name']} (user {r['user_id']}): " + "; ".join(names.get(i, i) for i in r["legislators"]) + "\n")
        so = raw.get("surname_only", {})
        fh.write(f"\n## Matched by last name only - check the first name is the same person ({len(so)})\n\n")
        for lid, filer in sorted(so.items(), key=lambda kv: names.get(kv[0], "")):
            fh.write(f"- {names.get(lid, lid)} = filer \"{filer}\"\n")
        none = [l for l in legislators if l["id"] not in people]
        fh.write(f"\n## Legislators with no filings linked ({len(none)})\n\n")
        for l in sorted(none, key=lambda x: x["name"]):
            fh.write(f"- {names[l['id']]}\n")
        fh.write("\n## Net worth as read from the latest e-filed Form 6 (spot-check against the PDF)\n\n")
        for lid, items in sorted(people.items(), key=lambda kv: names.get(kv[0], "")):
            nw = next((i for i in items if "net_worth" in i), None)
            if nw:
                fh.write(f"- {names[lid]}: {nw['year']} net worth ${nw['net_worth']:,.2f}; assets listed ${nw.get('assets_itemized', 0):,.2f}; "
                         f"liabilities ${nw.get('liabilities', 0):,.2f} — {nw['url']}\n")
            else:
                fh.write(f"- {names[lid]}: no net worth read ({len(items)} filings)\n")
    with_nw = sum(1 for items in people.values() if any("net_worth" in i for i in items))
    print(f"Florida disclosures: {len(people)} of {len(legislators)} legislators linked; {with_nw} with a net worth figure; "
          f"{len(raw['review'])} ambiguous", flush=True)


if __name__ == "__main__":
    main()
