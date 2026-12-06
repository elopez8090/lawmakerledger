"""Build the LawmakerLedger database from Open States people data.

Usage:
    python pipeline/build_db.py --people PATH_TO_openstates_people --out data

Reads every current state legislator (and their committees) from the
Open States "people" repository, cleans it, and writes:

  data/ledger.sqlite         the database (source of truth)
  site/src/data/*.json       compact files the website is built from

Open States people data is public domain:
https://github.com/openstates/people
"""

from __future__ import annotations

import argparse
import datetime as dt
import glob
import json
import os
import re
import sqlite3
import subprocess
import unicodedata
import urllib.parse
from collections import defaultdict

import yaml

from jurisdictions import STATES, chamber_name, chamber_slug, member_title

PARTY_SHORT = {
    "Democratic": "D", "Republican": "R", "Independent": "I",
    "Democratic-Farmer-Labor": "D", "Democratic/Working Families": "D",
    "Democratic/Progressive": "D", "Progressive/Democratic": "D",
    "Republican/Democratic": "R", "Libertarian": "L", "Green": "G",
    "Nonpartisan": "NP", "Forward": "F",
}

SOCIAL_URLS = {
    "twitter": "https://x.com/{}",
    "facebook": "https://www.facebook.com/{}",
    "instagram": "https://www.instagram.com/{}",
    "youtube": "https://www.youtube.com/{}",
}

SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE legislators (
  id TEXT PRIMARY KEY,           -- Open States ID, never changes
  state TEXT NOT NULL,
  slug TEXT NOT NULL,            -- page address within the state
  name TEXT NOT NULL,
  given_name TEXT, family_name TEXT,
  party TEXT NOT NULL, party_short TEXT NOT NULL,
  chamber TEXT NOT NULL,         -- upper / lower / legislature
  district TEXT NOT NULL,
  first_start TEXT,              -- earliest known start date in this legislature
  first_start_exact INTEGER,     -- 0 if earlier service exists without a start date
  current_start TEXT,            -- start of current seat
  email TEXT, image TEXT, website TEXT,
  source_url TEXT,               -- official page used as the citation
  record_url TEXT,               -- the Open States record this came from
  UNIQUE(state, slug)
);
CREATE TABLE offices (legislator_id TEXT, kind TEXT, address TEXT, phone TEXT, fax TEXT);
CREATE TABLE links (legislator_id TEXT, url TEXT, note TEXT);
CREATE TABLE social (legislator_id TEXT, network TEXT, handle TEXT, url TEXT);
CREATE TABLE committees (id TEXT PRIMARY KEY, state TEXT, chamber TEXT, name TEXT, parent TEXT, url TEXT);
CREATE TABLE memberships (committee_id TEXT, legislator_id TEXT, role TEXT);
"""


def slugify(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    return text or "member"


def district_slug(district: str) -> str:
    return slugify(district)


def current_roles(person: dict) -> list[dict]:
    today = dt.date.today().isoformat()
    roles = []
    for r in person.get("roles", []):
        end, start = r.get("end_date"), r.get("start_date")
        if end and str(end) < today:
            continue
        # Members-elect who haven't been sworn in yet are skipped for now;
        # they appear automatically on the day their term starts.
        if start and str(start) > today:
            continue
        roles.append(r)
    return roles


def repo_date(path: str) -> str:
    try:
        out = subprocess.run(
            ["git", "-C", path, "log", "-1", "--format=%cs"],
            capture_output=True, text=True, check=True,
        )
        return out.stdout.strip()
    except Exception:
        return dt.date.today().isoformat()


API_LINK = re.compile(r"execute-api\.|//api\.|/api/(v?\d|public)|\.json(\?|$)", re.I)


def page_link(url):
    """A link visitors can open. Data-feed (API) addresses show an error page, so drop them."""
    return None if not url or API_LINK.search(url) else url


# Photos: only from government websites (decided 2026-12-05). Open States also lists photos
# from Ballotpedia, newspapers, campaign and party-caucus sites and Google thumbnails; those
# are dropped and the page shows initials instead.
PHOTO_HOSTS_EXTRA = {"www.palegis.us", "www.senate.mn", "lawmakerdocuments.blob.core.usgovcloudapi.net"}


_PHOTO_CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache", "photos.json")
PHOTOS = json.load(open(_PHOTO_CACHE))["photos"] if os.path.exists(_PHOTO_CACHE) else {}  # pipeline/fetch_photos.py


def official_photo(url):
    if not url:
        return None
    host = urllib.parse.urlsplit(url).netloc.lower().split(":")[0]
    if host.endswith(".gov") or (host.endswith(".us") and ".state." in host) or host in PHOTO_HOSTS_EXTRA:
        return url
    return None


def official_url(person: dict, website: str | None) -> str | None:
    """Pick the legislature's own page for the member as the citation link."""
    for link in person.get("links", []):
        if link.get("note") == "homepage" and page_link(link.get("url")):
            return link.get("url")
    for src in person.get("sources", []):
        url = src.get("url", "")
        if page_link(url) and any(k in url for k in (".gov", "legis", "senate", "house", "assembly")):
            return url
    return page_link(website)


def load(people_dir: str):
    legislators, offices, links, social = [], [], [], []
    for state in sorted(STATES):
        for path in sorted(glob.glob(os.path.join(people_dir, "data", state, "legislature", "*.yml"))):
            with open(path) as fh:
                p = yaml.safe_load(fh)
            roles = [r for r in current_roles(p) if r.get("type") in ("upper", "lower", "legislature")]
            if not roles:
                continue
            role = roles[0]
            party = (p.get("party") or [{}])[-1].get("name", "Unknown")
            chamber = role["type"]
            leg_roles = [r for r in p.get("roles", []) if r.get("type") in ("upper", "lower", "legislature")]
            starts = [str(r["start_date"]) for r in leg_roles if r.get("start_date")]
            # If any earlier term has no start date, we can't know when service began.
            start_known = all(r.get("start_date") for r in leg_roles)
            website = (p.get("extras") or {}).get("website")
            homepage = next((l["url"] for l in p.get("links", []) if l.get("note") == "homepage"), None)
            legislators.append({
                "id": p["id"], "state": state, "name": p["name"].strip(),
                "given_name": p.get("given_name"), "family_name": p.get("family_name"),
                "party": party, "party_short": PARTY_SHORT.get(party, party[:1].upper()),
                "chamber": chamber, "district": str(role.get("district", "")).strip(),
                "first_start": min(starts) if starts else None,
                "first_start_exact": 1 if start_known else 0,
                "current_start": str(role.get("start_date")) if role.get("start_date") else None,
                "email": p.get("email"), "image": official_photo(p.get("image")) or (PHOTOS.get(p["id"]) or {}).get("url"),
                "website": page_link(website or homepage),
                "source_url": official_url(p, homepage),
                "record_url": "https://github.com/openstates/people/blob/main/data/"
                              f"{state}/legislature/{os.path.basename(path)}",
            })
            for o in p.get("offices", []) or []:
                offices.append((p["id"], o.get("classification", ""), o.get("address"),
                                o.get("voice"), o.get("fax")))
            for l in p.get("links", []) or []:
                links.append((p["id"], l.get("url"), l.get("note")))
            for net, handle in (p.get("ids") or {}).items():
                if net in SOCIAL_URLS and handle:
                    social.append((p["id"], net, handle, SOCIAL_URLS[net].format(handle)))
    return legislators, offices, links, social


def assign_slugs(legislators: list[dict]) -> None:
    by_state = defaultdict(list)
    for leg in legislators:
        by_state[leg["state"]].append(leg)
    for state, legs in by_state.items():
        counts = defaultdict(int)
        for leg in legs:
            counts[slugify(leg["name"])] += 1
        for leg in legs:
            base = slugify(leg["name"])
            if counts[base] > 1:
                prefix = {"upper": "sd", "lower": "hd", "legislature": "d"}[leg["chamber"]]
                base = f"{base}-{prefix}{district_slug(leg['district'])}"
            leg["slug"] = base


def load_committees(people_dir: str, ids: set[str]):
    committees, memberships = [], []
    for state in sorted(STATES):
        for path in sorted(glob.glob(os.path.join(people_dir, "data", state, "committees", "*.yml"))):
            with open(path) as fh:
                c = yaml.safe_load(fh)
            if c.get("classification") not in ("committee", "subcommittee"):
                continue
            url = next((l.get("url") for l in (c.get("links") or [])[::-1] if page_link(l.get("url"))), None)
            committees.append((c["id"], state, c.get("chamber", ""), c["name"], c.get("parent"), url))
            for m in c.get("members", []) or []:
                pid = m.get("person_id")
                if pid in ids:
                    memberships.append((c["id"], pid, m.get("role", "member")))
    return committees, memberships


def write_db(out_dir, legislators, offices, links, social, committees, memberships, updated):
    os.makedirs(out_dir, exist_ok=True)
    db_path = os.path.join(out_dir, "ledger.sqlite")
    if os.path.exists(db_path):
        os.remove(db_path)
    con = sqlite3.connect(db_path)
    con.executescript(SCHEMA)
    cols = ["id", "state", "slug", "name", "given_name", "family_name", "party", "party_short",
            "chamber", "district", "first_start", "first_start_exact", "current_start", "email", "image", "website",
            "source_url", "record_url"]
    con.executemany(f"INSERT INTO legislators ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                    [[leg[c] for c in cols] for leg in legislators])
    con.executemany("INSERT INTO offices VALUES (?,?,?,?,?)", offices)
    con.executemany("INSERT INTO links VALUES (?,?,?)", links)
    con.executemany("INSERT INTO social VALUES (?,?,?,?)", social)
    con.executemany("INSERT INTO committees VALUES (?,?,?,?,?,?)", committees)
    con.executemany("INSERT INTO memberships VALUES (?,?,?)", memberships)
    con.executemany("INSERT INTO meta VALUES (?,?)", [
        ("data_updated", updated), ("built_at", dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")),
        ("source", "Open States people data, https://github.com/openstates/people"),
    ])
    con.commit()
    return con


def export_json(con: sqlite3.Connection, site_data_dir: str) -> None:
    """Write the compact JSON files the Astro site reads at build time."""
    con.row_factory = sqlite3.Row
    os.makedirs(site_data_dir, exist_ok=True)
    meta = {r["key"]: r["value"] for r in con.execute("SELECT * FROM meta")}

    offices = defaultdict(list)
    for r in con.execute("SELECT * FROM offices"):
        offices[r["legislator_id"]].append({"kind": r["kind"], "address": r["address"],
                                            "phone": r["phone"], "fax": r["fax"]})
    social = defaultdict(list)
    for r in con.execute("SELECT * FROM social ORDER BY network"):
        social[r["legislator_id"]].append({"network": r["network"], "handle": r["handle"], "url": r["url"]})
    committees = defaultdict(list)
    for r in con.execute("""SELECT m.legislator_id, m.role, c.name, c.url, c.parent FROM memberships m
                            JOIN committees c ON c.id = m.committee_id ORDER BY c.name"""):
        committees[r["legislator_id"]].append({"name": r["name"], "role": r["role"], "url": r["url"],
                                               "sub": bool(r["parent"])})

    people, states = [], {}
    for r in con.execute("SELECT * FROM legislators ORDER BY state, chamber, family_name, name"):
        leg = dict(r)
        leg["chamber_name"] = chamber_name(leg["state"], leg["chamber"])
        leg["chamber_slug"] = chamber_slug(leg["state"], leg["chamber"])
        leg["title"] = member_title(leg["state"], leg["chamber"])
        leg["offices"] = offices.get(leg["id"], [])
        leg["social"] = social.get(leg["id"], [])
        leg["committees"] = committees.get(leg["id"], [])
        people.append(leg)
        st = states.setdefault(leg["state"], {"code": leg["state"], "name": STATES[leg["state"]],
                                              "chambers": {}})
        ch = st["chambers"].setdefault(leg["chamber_slug"], {"slug": leg["chamber_slug"],
                                                             "name": leg["chamber_name"],
                                                             "type": leg["chamber"], "seats": 0,
                                                             "parties": {}})
        ch["seats"] += 1
        ch["parties"][leg["party"]] = ch["parties"].get(leg["party"], 0) + 1

    for st in states.values():
        st["chambers"] = sorted(st["chambers"].values(), key=lambda c: {"upper": 0, "legislature": 0}.get(c["type"], 1))
        st["total"] = sum(c["seats"] for c in st["chambers"])

    with open(os.path.join(site_data_dir, "legislators.json"), "w") as fh:
        json.dump(people, fh, separators=(",", ":"), ensure_ascii=False)
    with open(os.path.join(site_data_dir, "states.json"), "w") as fh:
        json.dump(sorted(states.values(), key=lambda s: s["name"]), fh, indent=1, ensure_ascii=False)
    with open(os.path.join(site_data_dir, "meta.json"), "w") as fh:
        json.dump(meta, fh, indent=1)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--people", required=True, help="path to a clone of openstates/people")
    ap.add_argument("--out", default="data")
    ap.add_argument("--site-data", default="site/src/data")
    args = ap.parse_args()

    legislators, offices, links, social = load(args.people)
    assign_slugs(legislators)
    ids = {l["id"] for l in legislators}
    committees, memberships = load_committees(args.people, ids)
    con = write_db(args.out, legislators, offices, links, social, committees, memberships,
                   repo_date(args.people))
    export_json(con, args.site_data)
    print(f"{len(legislators)} legislators, {len(committees)} committees, "
          f"{len(memberships)} committee seats, {len(offices)} offices")


if __name__ == "__main__":
    main()
