"""Fetch bills, sponsors and roll-call votes for deep-data states from Open States.

Usage (after build_db.py):
    python pipeline/fetch_bills.py            # fetch updates + continue backfill, then export
    python pipeline/fetch_bills.py --no-fetch # just re-export from the saved cache

How it stays inside the free API plan:
  1. Nightly update: bills changed since the last successful run (usually a few pages).
  2. Backfill: older bills, a fixed number of pages per night, oldest first, until the
     whole session is stored. Progress is saved, so each night continues where it stopped.
  If the API says "slow down" or fails, we stop early and keep what we have.

Matching: votes and sponsorships carry Open States person IDs, the same IDs our
profiles use. We link ONLY on those IDs. Votes by people who are no longer in
office are kept in the totals but not shown on any profile.

Cache: pipeline/cache/bills_{state}.json.gz (compact, committed nightly).
Output: site/src/data/records/{state}.json for the website.
"""

from __future__ import annotations

import argparse
import datetime as dt
import gzip
import json
import os
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE_DIR = os.path.join(ROOT, "pipeline", "cache")
DB = os.path.join(ROOT, "data", "ledger.sqlite")
OUT_DIR = os.path.join(ROOT, "site", "src", "data", "records")
API = "https://v3.openstates.org/bills"

# Deep-data states and the session(s) we cover. Add a state here to turn it on.
STATES = {
    "ny": {"sessions": ["2025-2026"],
           "bill_url": "https://www.nysenate.gov/legislation/bills/{year}/{id}"},
    # Florida: the House and Senate number bills separately, so we link each bill to the official
    # page Open States lists as its source (bill_url None = use that source link).
    "fl": {"sessions": ["2025", "2026"], "bill_url": None},
}

PAUSE = 6.5                 # seconds between requests
BACKFILL_PAGES = 220        # max pages per state per night (20 bills each)
TIME_BUDGET = 30 * 60       # stop fetching after 30 minutes either way


class SlowDown(Exception):
    pass


NY_SENATE_API = re.compile(r"legislation\.nysenate\.gov/api/3/bills/(\d{4})-\d{4}/([A-Za-z]\d+[A-Za-z]?)")


def public_link(url):
    """Visitors can't open data-feed (API) addresses: they need a key and show an error.
    NY Senate API bill links become the public bill page; other API links are dropped."""
    if not url:
        return None
    m = NY_SENATE_API.search(url)
    if m:
        return f"https://www.nysenate.gov/legislation/bills/{m.group(1)}/{m.group(2).upper()}"
    if re.search(r"execute-api\.|//api\.|/api/(v?\d|public)", url, re.I):
        return None
    return url


def api_get(key, params):
    url = API + "?" + urllib.parse.urlencode(params, doseq=True)
    for attempt in range(4):
        req = urllib.request.Request(url, headers={"X-API-KEY": key, "User-Agent": "LawmakerLedger nightly"})
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429:
                if attempt >= 1:
                    raise SlowDown("rate limited")
                time.sleep(60)
                continue
            if e.code >= 500:
                time.sleep(15)
                continue
            raise RuntimeError(f"HTTP {e.code}: {e.read().decode()[:200]}")
        except urllib.error.URLError as e:
            time.sleep(15)
            last = e
    raise RuntimeError("gave up after retries")


# ------------------------------------------------------------------ cache
def cache_path(state):
    return os.path.join(CACHE_DIR, f"bills_{state}.json.gz")


def load_cache(state):
    p = cache_path(state)
    if os.path.exists(p):
        with gzip.open(p, "rt") as fh:
            return json.load(fh)
    return {"bills": {}, "progress": {}, "last_update": None, "pids": []}


def save_cache(state, cache):
    os.makedirs(CACHE_DIR, exist_ok=True)
    tmp = cache_path(state) + ".tmp"
    with gzip.open(tmp, "wt") as fh:
        json.dump(cache, fh, separators=(",", ":"))
    os.replace(tmp, cache_path(state))


OPTION = {"yes": "Y", "no": "N", "absent": "A", "excused": "E", "not voting": "NV", "abstain": "AB", "other": "O"}


def compact_bill(b, pid_ix):
    """Keep only what the site needs, in a small form. Person IDs are stored as small
    numbers (positions in cache["pids"]) to keep the file small."""
    sponsors = []
    for s in b.get("sponsorships") or []:
        pid = (s.get("person") or {}).get("id")
        sponsors.append([pid, 1 if s.get("primary") else 0, s.get("name")])
    votes = []
    for v in b.get("votes") or []:
        people = defaultdict(list)
        unlinked = 0
        for pv in v.get("votes") or []:
            pid = (pv.get("voter") or {}).get("id")
            opt = OPTION.get((pv.get("option") or "").lower(), "O")
            if pid:
                people[opt].append(pid_ix(pid))
            else:
                unlinked += 1
        src = next((s.get("url") for s in v.get("sources") or [] if s.get("url")), None)
        votes.append({
            "id": v.get("id"), "date": (v.get("start_date") or "")[:10],
            "org": (v.get("organization") or {}).get("classification") or (v.get("organization") or {}).get("name"),
            "motion": v.get("motion_text") or "", "result": v.get("result") or "",
            "counts": {OPTION.get(c["option"], c["option"]): c["value"] for c in v.get("counts") or []},
            "people": dict(people), "unlinked": unlinked, "source": src,
        })
    return {
        "id": b.get("identifier"), "title": (b.get("title") or "").strip(),
        "session": b.get("session"), "class": b.get("classification") or [],
        "from": (b.get("from_organization") or {}).get("classification"),
        "first": b.get("first_action_date"), "latest": b.get("latest_action_date"),
        "latest_desc": b.get("latest_action_description"),
        "sponsors": sponsors, "votes": votes, "updated": b.get("updated_at"),
        "src": next((x.get("url") for x in b.get("sources") or [] if x.get("url")), None),
    }


def fetch_state(state, cfg, key, deadline):
    cache = load_cache(state)
    stats = Counter()
    run_started = dt.datetime.now(dt.timezone.utc)
    include = ["votes", "sponsorships"] + (["sources"] if not cfg.get("bill_url") else [])

    cache.setdefault("pids", [])
    lookup = {p: i for i, p in enumerate(cache["pids"])}

    def pid_ix(pid):
        if pid not in lookup:
            lookup[pid] = len(cache["pids"])
            cache["pids"].append(pid)
        return lookup[pid]

    def ts(b):
        # Full-precision "last updated" time, without the time zone (the API compares in UTC).
        return (b.get("updated_at") or "").replace("+00:00", "").replace("Z", "")

    def take(results):
        for b in results:
            cache["bills"][f'{b.get("session")}|{b.get("identifier")}'] = compact_bill(b, pid_ix)
            stats["bills"] += 1

    try:
        for session in cfg["sessions"]:
            # Walk the session in order of "last updated", remembering exactly where we stopped
            # (a cursor). The first nights fill in the whole session; after that the same walk
            # picks up only bills that changed. Sorting by update time with a saved cursor never
            # skips a bill, unlike paging through bills that share the same filing date.
            prog = cache["progress"].get(session) or {}
            if "cursor" not in prog:
                prog = {"cursor": "2000-01-01T00:00:00", "page": 1, "caught_up": False}
            cache["progress"][session] = prog
            pages_tonight = 0
            while pages_tonight < BACKFILL_PAGES and time.time() < deadline:
                data = api_get(key, {"jurisdiction": state, "session": session, "updated_since": prog["cursor"],
                                     "sort": "updated_asc", "per_page": 20, "page": prog["page"], "include": include})
                time.sleep(PAUSE)
                results = data.get("results", [])
                take(results)
                stats["requests"] += 1
                pages_tonight += 1
                prog["remaining_pages"] = data.get("pagination", {}).get("max_page", 0) - prog["page"]
                stamps = [ts(b) for b in results if ts(b)]
                if len(results) < 20:
                    prog["caught_up"], prog["page"] = True, 1
                    if stamps:
                        prog["cursor"] = max(stamps)
                    break
                prog["caught_up"] = False
                newest = max(stamps) if stamps else ""
                if newest and newest > prog["cursor"] and sum(1 for t in stamps if t == newest) < 20:
                    # Move the cursor to the newest timestamp on this page. Bills stamped exactly
                    # then are read again next time (harmless), so nothing is skipped.
                    prog["cursor"], prog["page"] = newest, 1
                else:
                    prog["page"] += 1   # a whole page shares one timestamp (rare): page within it
                if pages_tonight % 25 == 0:
                    save_cache(state, cache)
            # Completeness check: compare what we hold with the API's total for the session.
            if prog.get("caught_up") and time.time() < deadline:
                total = api_get(key, {"jurisdiction": state, "session": session, "per_page": 1, "page": 1}).get("pagination", {}).get("total_items")
                time.sleep(PAUSE)
                held = sum(1 for k in cache["bills"] if k.startswith(session + "|"))
                prog["api_total"], prog["held"] = total, held
                if total is not None and held < total:
                    print(f"{state} {session}: holding {held} of {total} bills; re-walking from the start.", flush=True)
                    prog.update({"cursor": "2000-01-01T00:00:00", "page": 1, "caught_up": False})
        cache["last_update"] = run_started.isoformat(timespec="seconds")
    except SlowDown:
        print(f"{state}: API asked us to slow down; stopping for tonight.", flush=True)
    except RuntimeError as e:
        print(f"{state}: fetch error ({e}); keeping what we have.", flush=True)
    save_cache(state, cache)
    prog_txt = {s: ("complete" if p.get("caught_up") else f'about {p.get("remaining_pages", "?")} pages to go')
                   + f' (held {p.get("held", "?")} of {p.get("api_total", "?")})'
                for s, p in cache["progress"].items()}
    print(f"{state}: {stats['bills']} bills fetched in {stats['requests']} requests; "
          f"{len(cache['bills'])} stored; backfill pages {prog_txt}", flush=True)
    return cache


# ------------------------------------------------------------------ export
def export_state(state, cfg, cache):
    con = sqlite3.connect(DB)
    # Caucus = D / R / other, so fusion labels like "Democratic/Working Families" group correctly.
    people = {r[0]: {"party": r[1], "chamber": r[2]}
              for r in con.execute("SELECT id, party_short, chamber FROM legislators WHERE state = ?", (state,))}
    pids = cache.get("pids", [])

    bills = list(cache["bills"].values())
    bills.sort(key=lambda b: (b.get("latest") or "", b["id"]), reverse=True)
    bill_index = {}
    out_bills = []
    for b in bills:
        year = (b.get("session") or "")[:4]
        bill_index[f'{b["session"]}|{b["id"]}'] = len(out_bills)
        out_bills.append({
            "id": b["id"], "t": b["title"][:300], "s": b["session"],
            "st": b.get("latest_desc") or "", "d": (b.get("latest") or "")[:10],
            "u": cfg["bill_url"].format(year=year, id=b["id"].replace(" ", "")) if cfg.get("bill_url") else (public_link(b.get("src")) or ""),
        })

    votes_out = []
    per_person = defaultdict(lambda: {"v": [], "sp": [], "co": []})
    for b in bills:
        bi = bill_index[f'{b["session"]}|{b["id"]}']
        for pid, primary, _name in b.get("sponsors") or []:
            if pid in people:
                per_person[pid]["sp" if primary else "co"].append(bi)
        for v in b.get("votes") or []:
            vi = len(votes_out)
            votes_out.append({"b": bi, "d": v["date"], "m": v["motion"][:120], "o": v["org"],
                              "r": v["result"], "c": v["counts"], "src": public_link(v.get("source"))})
            # Party majority position for this vote (yes vs no only).
            decoded = {opt: [pids[i] for i in ixs] for opt, ixs in v["people"].items()}
            party_yes, party_no = Counter(), Counter()
            for opt, plist in decoded.items():
                for pid in plist:
                    if pid in people:
                        if opt == "Y":
                            party_yes[people[pid]["party"]] += 1
                        elif opt == "N":
                            party_no[people[pid]["party"]] += 1
            for opt, plist in decoded.items():
                for pid in plist:
                    if pid not in people:
                        continue
                    p = people[pid]["party"]
                    y, n = party_yes[p], party_no[p]
                    with_party = None
                    if opt in ("Y", "N") and y != n:
                        with_party = 1 if (opt == "Y") == (y > n) else 0
                    per_person[pid]["v"].append([vi, opt, with_party])

    summary = {}
    for pid, rec in per_person.items():
        opts = Counter(o for _, o, _ in rec["v"])
        cast = opts["Y"] + opts["N"]
        missed = opts["A"] + opts["E"] + opts["NV"]
        party_votes = [w for _, _, w in rec["v"] if w is not None]
        rec["v"].sort(key=lambda x: (votes_out[x[0]]["d"], x[0]), reverse=True)
        summary[pid] = {
            "votes": len(rec["v"]), "yes": opts["Y"], "no": opts["N"], "missed": missed,
            "missed_pct": round(100 * missed / len(rec["v"]), 1) if rec["v"] else None,
            "with_party_pct": round(100 * sum(party_votes) / len(party_votes), 1) if party_votes else None,
            "sponsored": len(rec["sp"]), "cosponsored": len(rec["co"]),
        }

    os.makedirs(OUT_DIR, exist_ok=True)
    prog = cache.get("progress", {})
    out = {
        "state": state, "sessions": cfg["sessions"], "updated": cache.get("last_update"),
        "complete": all(p.get("caught_up") for p in prog.values()) if prog else False,
        "bills": out_bills, "votes": votes_out,
        "people": {pid: {"summary": summary[pid], **rec} for pid, rec in per_person.items()},
    }
    with open(os.path.join(OUT_DIR, f"{state}.json"), "w") as fh:
        json.dump(out, fh, separators=(",", ":"), ensure_ascii=False)
    print(f"{state}: exported {len(out_bills)} bills, {len(votes_out)} roll calls, "
          f"{len(per_person)} current legislators with records", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-fetch", action="store_true")
    args = ap.parse_args()
    key = os.environ.get("OPENSTATES_API_KEY")
    end = time.time() + TIME_BUDGET
    os.makedirs(OUT_DIR, exist_ok=True)
    states = list(STATES.items())
    for i, (state, cfg) in enumerate(states):
        # Share the nightly time fairly: each state gets an equal part of what's left,
        # so one state's long backfill can't starve the others.
        deadline = time.time() + (end - time.time()) / (len(states) - i)
        if key and not args.no_fetch:
            cache = fetch_state(state, cfg, key, deadline)
        else:
            print(f"{state}: not fetching; using the saved copy.")
            cache = load_cache(state)
        export_state(state, cfg, cache)


if __name__ == "__main__":
    main()
