"""Pre-launch quality check of the built website (site/dist).

Run after `npm run build`:  python pipeline/qa_site.py
Only runs in the nightly workflow when a commit message contains [qa]
(it requests every legislator photo once, so it isn't run every night).

Writes reports/site_qa.md. Never fails the build: it only reports.
"""

import collections
import concurrent.futures as cf
import html as htmllib
import json
import os
import random
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

DIST = "site/dist"
OUT = "reports/site_qa.md"
UA = "LawmakerLedger link check (+https://lawmakerledger.com/about/)"
random.seed(1)

HREF = re.compile(r'''(?:href|src)\s*=\s*["']([^"'#]+)(#[^"']*)?["']''', re.I)
IDS = re.compile(r'''\sid\s*=\s*["']([^"']+)["']''', re.I)
TITLE = re.compile(r"<title>([^<]*)</title>", re.I)
DESC = re.compile(r'<meta name="description" content="([^"]*)"', re.I)


def page_files():
    for root, _, files in os.walk(DIST):
        if "/pagefind" in root or "/_astro" in root:
            continue
        for f in files:
            if f.endswith(".html"):
                yield os.path.join(root, f)


def url_of(path):
    rel = os.path.relpath(path, DIST).replace(os.sep, "/")
    if rel.endswith("index.html"):
        rel = rel[: -len("index.html")]
    return "/" + rel


def exists(target):
    target = urllib.parse.unquote(target.split("?")[0])
    p = os.path.join(DIST, target.lstrip("/"))
    return (os.path.isfile(p) or os.path.isfile(os.path.join(p, "index.html"))
            or os.path.isfile(p + ".html"))


def fetch(url, tries=2):
    """Returns (status, final_url, content_type). status 0 = no answer."""
    last = (0, url, "")
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Range": "bytes=0-2047"})
            with urllib.request.urlopen(req, timeout=20) as r:
                r.read(2048)
                return r.status, r.geturl(), r.headers.get("Content-Type", "")
        except urllib.error.HTTPError as e:
            last = (e.code, url, "")
            if e.code in (404, 410):
                return last
        except Exception as e:  # timeouts, TLS, DNS
            last = (0, url, type(e).__name__ + ": " + str(e)[:80])
        time.sleep(1 + i)
    return last


def main():
    pages = list(page_files())
    ids_by_page, links, titles, descs = {}, [], collections.defaultdict(list), {}
    external = collections.defaultdict(set)  # url -> pages
    for path in pages:
        html = open(path, encoding="utf-8").read()
        u = url_of(path)
        ids_by_page[u] = set(IDS.findall(html))
        t = TITLE.search(html)
        titles[htmllib.unescape(t.group(1)) if t else ""].append(u)
        d = DESC.search(html)
        descs[u] = htmllib.unescape(d.group(1)) if d else None
        for m in HREF.finditer(html):
            target, frag = htmllib.unescape(m.group(1)), m.group(2)
            if target.startswith("https://lawmakerledger.com"):
                target = target[len("https://lawmakerledger.com"):] or "/"
            if target.startswith("/") and not target.startswith("//"):
                links.append((u, target, frag))
            elif target.startswith("http"):
                external[target].add(u)

    broken = [(u, t) for u, t, _ in links if not exists(t) and "${" not in t and t != "/404/"]
    bad_frag = []
    for u, t, frag in links:
        if frag and len(frag) > 1 and exists(t):
            tu = t if t.endswith("/") else t + "/"
            if tu in ids_by_page and frag[1:] not in ids_by_page[tu]:
                bad_frag.append((u, t + frag))
    dup_titles = {t: us for t, us in titles.items() if len(us) > 1 and not any(
        x.startswith("/404") for x in us)}
    no_desc = [u for u, d in descs.items() if not d and not u.startswith("/404")]
    long_desc = [u for u, d in descs.items() if d and len(d) > 160]

    # Photos: every legislator image, fetched the way a browser on https would.
    people = json.load(open("site/src/data/legislators.json"))
    photos = {}
    for p in people:
        if p.get("image"):
            photos.setdefault(p["image"], []).append(f"/{p['state']}/{p['slug']}/")
    no_photo = [f"/{p['state']}/{p['slug']}/" for p in people if not p.get("image")]

    def check_photo(src):
        https = "https://" + src[len("http://"):] if src.startswith("http://") else src
        st, final, ctype = fetch(https)
        note = ""
        if src.startswith("http://"):
            note = "http link (browser upgrades to https)"
        return src, st, ctype, note

    offline = os.environ.get("QA_OFFLINE")
    if offline:
        photos = {}
    photo_res = {}
    with cf.ThreadPoolExecutor(24) as ex:
        for src, st, ctype, note in ex.map(check_photo, photos):
            photo_res[src] = (st, ctype, note)
    bad_photos = {s: r for s, r in photo_res.items()
                  if not (200 <= r[0] < 300 and r[1].startswith("image"))}

    # Outside links: up to 15 random links per website.
    by_host = collections.defaultdict(list)
    social = ("facebook.com", "x.com", "twitter.com", "instagram.com", "youtube.com",
              "linkedin.com", "tiktok.com", "threads.net", "bsky.app")
    for url in external:
        if urllib.parse.urlsplit(url).netloc.lower().removeprefix("www.").endswith(social):
            continue
        by_host[urllib.parse.urlsplit(url).netloc.lower()].append(url)
    sample = []
    for host, urls in by_host.items():
        if not offline:
            sample += random.sample(sorted(urls), min(15, len(urls)))
    ext_res = {}
    with cf.ThreadPoolExecutor(16) as ex:
        for url, res in zip(sample, ex.map(fetch, sample)):
            ext_res[url] = res
    bad_ext = {u: r for u, r in ext_res.items() if not (200 <= r[0] < 400)}

    files = sum(len(f) for _, _, f in os.walk(DIST))
    L = [f"# Site quality check — {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())}", "",
         f"- Pages checked: {len(pages):,}; files in site: {files:,} (free-plan limit 20,000)",
         f"- Internal links: {len(links):,} — broken: **{len(broken)}**, broken #anchors: {len(bad_frag)}",
         f"- Duplicate page titles: {len(dup_titles)}; pages without description: {len(no_desc)}; descriptions > 160 chars: {len(long_desc)}",
         f"- Photos: {len(photos):,} distinct; not loading: **{len(bad_photos)}**; legislators without a photo: {len(no_photo)}",
         f"- Outside links: {len(external):,} distinct on {len(by_host)} websites; sampled {len(sample)}; problems: **{len(bad_ext)}**",
         ""]

    def section(title, rows, limit=200):
        L.append(f"## {title} ({len(rows)})")
        L.extend(rows[:limit])
        if len(rows) > limit:
            L.append(f"- … {len(rows) - limit} more")
        L.append("")

    section("Broken internal links", [f"- {u} → `{t}`" for u, t in sorted(set(broken))])
    section("Broken #anchors", [f"- {u} → `{t}`" for u, t in sorted(set(bad_frag))])
    section("Duplicate titles", [f"- \"{t}\": {', '.join(us[:5])}" for t, us in sorted(dup_titles.items())])
    section("Pages without description", [f"- {u}" for u in no_desc])
    st_count = collections.Counter(r[0] for r in bad_photos.values())
    section("Photos not loading (status: count " + ", ".join(f"{k}: {v}" for k, v in st_count.most_common()) + ")",
            [f"- {r[0]} {s} {r[1][:40]} — {', '.join(photos[s][:3])}" for s, r in sorted(bad_photos.items())], 400)
    host_bad = collections.Counter(urllib.parse.urlsplit(u).netloc for u in bad_ext)
    ph = collections.Counter((urllib.parse.urlsplit(s).netloc, r[0], r[1].split(";")[0][:25]) for s, r in bad_photos.items())
    tot = collections.Counter(urllib.parse.urlsplit(s).netloc for s in photos)
    section("Photo problems by website (host, status, type: count of total)",
            [f"- {h} {st} {ct or '-'}: {n} of {tot[h]}" for (h, st, ct), n in ph.most_common()])
    section("Outside link problems by website", [f"- {h}: {n} of {min(15, len(by_host[h]))} sampled (site has {len(by_host[h])} links)"
                                                 for h, n in host_bad.most_common()])
    section("Outside link problems", [f"- {r[0]} {u} {r[2][:60]} (on {sorted(external[u])[0]})" for u, r in sorted(bad_ext.items())], 300)
    os.makedirs("reports", exist_ok=True)
    open(OUT, "w").write("\n".join(L) + "\n")
    print("\n".join(L[:9]))


if __name__ == "__main__":
    main()
    sys.exit(0)
