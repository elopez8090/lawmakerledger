"""Checks the built website before it's published.

Run after `npm run build`:  python pipeline/check_site.py
Fails if any legislator is missing a page, or a page lacks its title or name.
"""

import json
import os
import re
import sys

DIST = "site/dist"
people = json.load(open("site/src/data/legislators.json"))
problems = []

for p in people:
    path = os.path.join(DIST, p["state"], p["slug"], "index.html")
    if not os.path.exists(path):
        problems.append(f"missing page: /{p['state']}/{p['slug']}/")
        continue
    html = open(path, encoding="utf-8").read()
    if p["name"].replace("&", "&amp;") not in html and p["name"] not in html:
        problems.append(f"name not on page: /{p['state']}/{p['slug']}/")
    if not re.search(r"<title>[^<]{10,}</title>", html):
        problems.append(f"no title: /{p['state']}/{p['slug']}/")

files = sum(len(f) for _, _, f in os.walk(DIST))
if files > 20000:
    problems.append(f"{files} files: over Cloudflare's free-plan limit of 20,000")

for p in problems[:50]:
    print("FAILED:", p)
if problems:
    print(f"{len(problems)} problems found.")
    sys.exit(1)
print(f"Site OK: {len(people)} legislator pages, {files} files.")
