"""Official photos for states where Open States' photo isn't from a government site.

Run after build_db.py:  python pipeline/fetch_photos.py [--no-fetch]

Only official legislature sources, and no name guessing:
- NH: each member's own official page (the gc.nh.gov link Open States gives for that
  person). The photo is used only if that page shows the member's last name.
  House pages show 'nophoto.jpg' for members without a photo; those keep initials.
- IN: the General Assembly's member list (iga.in.gov/api/getLegislators). A photo is used
  only when chamber + district + last name all match exactly.

Writes pipeline/cache/photos.json (committed; keyed by Open States person ID) and adds the
photos to site/src/data/legislators.json. build_db.py also applies the cache.
Unsure cases: reports/photos_review.md. Re-checked weekly.
"""

import calendar
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(ROOT, "pipeline", "cache", "photos.json")
LEGIS = os.path.join(ROOT, "site", "src", "data", "legislators.json")
REPORT = os.path.join(ROOT, "reports", "photos_review.md")
UA = "LawmakerLedger (+https://lawmakerledger.com/about/)"
REFRESH_DAYS = 7


def get(url, method="GET", tries=3):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, method=method, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status, r.geturl(), r.headers.get("Content-Type", ""), (r.read() if method == "GET" else b"")
        except urllib.error.HTTPError as e:
            if e.code in (404, 410):
                return e.code, url, "", b""
            last = e
        except Exception as e:  # network hiccup
            last = e
        time.sleep(2 * (i + 1))
    raise RuntimeError(f"{url}: {last}")


def plain(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z]+", " ", s).strip()


def is_image(url):
    st, _, ctype, _ = get(url, method="HEAD")
    return st == 200 and ctype.startswith("image")


# ------------------------------------------------------------------ New Hampshire
NH_PHOTO = re.compile(r'<img[^>]+src="([^"]*(?:/memberpics/|/images/senators/)[^"]+)"', re.I)


def nh(people, out, review):
    for p in people:
        page = p.get("source_url") or ""
        host = urllib.parse.urlsplit(page).netloc.lower()
        if host not in ("gc.nh.gov", "www.gencourt.state.nh.us", "gencourt.state.nh.us"):
            review.append(f"- NH {p['name']} (`{p['slug']}`): no official member page link")
            continue
        page = page.replace("www.gencourt.state.nh.us/Senate/", "gc.nh.gov/senate/").replace(
            "www.gencourt.state.nh.us", "gc.nh.gov").replace("//gencourt.state.nh.us", "//gc.nh.gov")
        try:
            st, final, _, body = get(page)
        except RuntimeError as e:  # one dropped page shouldn't stop the rest
            review.append(f"- NH {p['name']} (`{p['slug']}`): member page didn't load ({e}); will retry next week")
            continue
        html = body.decode("utf-8", "replace")
        if st != 200:
            review.append(f"- NH {p['name']} (`{p['slug']}`): member page returned {st}: {page}")
            continue
        m = NH_PHOTO.search(html)
        if not m or "nophoto" in m.group(1).lower():
            continue  # the legislature has no photo for this member
        if plain(p["family_name"]) not in plain(re.sub(r"<[^>]+>", " ", html)):
            review.append(f"- NH {p['name']} (`{p['slug']}`): member page doesn't show the name: {page}")
            continue
        url = urllib.parse.urljoin(final, m.group(1))
        try:
            ok = is_image(url)
        except RuntimeError:
            ok = False
        if ok:
            out[p["id"]] = {"url": url, "source": page}
        else:
            review.append(f"- NH {p['name']} (`{p['slug']}`): photo didn't load: {url}")
        time.sleep(1)  # be gentle with the legislature's server


# ------------------------------------------------------------------ Indiana
IN_SAVED = os.path.join(ROOT, "pipeline", "cache", "in_roster.json")


def indiana(people, out, review):
    year = time.gmtime().tm_year
    roster, live = {}, True
    for y in (year, year - 1):  # the newer session wins
        try:
            st, _, _, body = get(f"https://iga.in.gov/api/getLegislators?session_lpid=session_{y}")
            rows = json.loads(body).get("legislators", []) if st == 200 else []
        except Exception:
            rows = []
        for l in rows:
            ch = "upper" if l.get("honorific") == "Senator" else "lower"
            roster.setdefault((ch, str(l.get("district"))), []).append((y, l))
    if not roster:
        # iga.in.gov refuses GitHub's servers: use the saved copy of the official list
        # (its photos were checked in a browser when it was saved).
        live = False
        saved = json.load(open(IN_SAVED))
        y = saved["session_year"]
        for l in saved["legislators"]:
            roster.setdefault((l["chamber"], str(l["district"])), []).append(
                (y, {"lastname": l["lastname"], "lpid": l["lpid"], "url": f"/legislative/{y}/legislators/{l['lpid']}"}))
        print(f"in: live list unavailable; using saved official list from {saved['saved']}")
    for p in people:
        cands = [(y, l) for y, l in roster.get((p["chamber"], str(p["district"])), [])
                 if plain(l.get("lastname")) == plain(p["family_name"])]
        if not cands:
            review.append(f"- IN {p['name']} (`{p['slug']}`): no member with this chamber, district and last name in the IGA list")
            continue
        y, l = max(cands, key=lambda c: c[0])
        ga = (y - 1777) // 2  # 124th General Assembly = 2025-2026
        ch = "senate" if p["chamber"] == "upper" else "house"
        url = f"https://iga.in.gov/images/legislators/{ga}/{y}/{ch}/{l['lpid']}.jpg"
        if not live or is_image(url):
            out[p["id"]] = {"url": url, "source": f"https://iga.in.gov{l.get('url', '')}"}
        else:
            review.append(f"- IN {p['name']} (`{p['slug']}`): photo didn't load: {url}")


STATES = {"nh": nh, "in": indiana}

# Photos checked by hand in a browser on each legislature's own site (their sites refuse
# GitHub's servers): OK, LA, MI. Matched on state + chamber + district + last name.
CHECKED = os.path.join(ROOT, "pipeline", "overrides", "official_photos.csv")


def same_last_name(a, b):
    """Exact, or one full last name begins the other ('Alonso' / 'Alonso Sandoval')."""
    a, b = plain(a), plain(b)
    return a == b or (a + " ").startswith(b + " ") or (b + " ").startswith(a + " ")


def apply_checked(people, review):
    import csv
    if not os.path.exists(CHECKED):
        return 0
    rows = list(csv.DictReader(open(CHECKED, encoding="utf-8")))
    states = {r["state"] for r in rows}
    by_seat = {}
    for r in rows:
        by_seat.setdefault((r["state"], r["chamber"], str(r["district"])), []).append(r)
    used, added = set(), 0
    for p in people:
        if p["state"] not in states or p.get("image"):
            continue
        hits = [r for r in by_seat.get((p["state"], p["chamber"], str(p["district"])), [])
                if same_last_name(r["last_name"], p["family_name"])]
        if len(hits) == 1:
            p["image"] = hits[0]["photo_url"]
            used.add(id(hits[0]))
            added += 1
        elif hits:
            review.append(f"- {p['state'].upper()} {p['name']} (`{p['slug']}`): more than one checked photo for this seat")
        else:
            review.append(f"- {p['state'].upper()} {p['name']} (`{p['slug']}`): no official photo for this seat and name "
                          "(the legislature's list may show a different member)")
    return added


def main():
    people = json.load(open(LEGIS))
    cache = json.load(open(CACHE)) if os.path.exists(CACHE) else None
    fresh = cache and (time.time() - calendar.timegm(time.strptime(cache["fetched_at"], "%Y-%m-%dT%H:%M:%SZ"))) / 86400 < REFRESH_DAYS
    if "--no-fetch" in sys.argv and cache:
        print("Photos: using the saved copy (--no-fetch).")
    elif fresh:
        print("Photos: saved copy is less than a week old.")
    else:
        photos, review, failed = {}, [], False
        for st, fn in STATES.items():
            group = [p for p in people if p["state"] == st]
            try:
                fn(group, photos, review)
            except Exception as e:
                failed = True
                print(f"{st}: FAILED {e}; keeping saved photos for this state")
                if cache:
                    ids = {p["id"] for p in group}
                    photos.update({k: v for k, v in cache["photos"].items() if k in ids})
        # After a failure, date the copy as stale so the next run tries again.
        stamp = time.gmtime(time.time() - (REFRESH_DAYS + 1) * 86400 if failed else time.time())
        cache = {"fetched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", stamp), "photos": photos, "review": review}
        os.makedirs(os.path.dirname(CACHE), exist_ok=True)
        json.dump(cache, open(CACHE, "w"), indent=0, sort_keys=True)
    if not cache:
        print("Photos: no saved copy yet; skipping.")
        return
    added = 0
    for p in people:
        if not p.get("image") and p["id"] in cache["photos"]:
            p["image"] = cache["photos"][p["id"]]["url"]
            added += 1
    checked_review = []
    added += apply_checked(people, checked_review)
    json.dump(people, open(LEGIS, "w"), ensure_ascii=False, separators=(",", ":"))
    os.makedirs(os.path.dirname(REPORT), exist_ok=True)
    with open(REPORT, "w") as fh:
        fh.write(f"# Official photo review ({cache['fetched_at'][:10]})\n\n")
        for st in list(STATES) + ["ok", "la", "mi"]:
            n = sum(1 for p in people if p["state"] == st)
            h = sum(1 for p in people if p["state"] == st and p.get("image"))
            fh.write(f"- {st.upper()}: {h} of {n} legislators have an official photo\n")
        rev = cache["review"] + checked_review
        fh.write(f"\n## Not used - check by hand ({len(rev)})\n\n" + "\n".join(rev) + "\n")
    print(f"Photos: {len(cache['photos'])} official photos found; {added} added to profiles; {len(cache['review']) + len(checked_review)} for review.")


if __name__ == "__main__":
    main()
