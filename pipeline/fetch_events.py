"""Fetch upcoming legislative events (hearings, meetings, floor sessions) from Open States.

Usage (run after build_db.py):
    python pipeline/fetch_events.py

- Needs OPENSTATES_API_KEY. Without it, or if the API fails, the last good copy
  in pipeline/cache/events_raw.json is reused, so the site still builds.
- Links events to committees and legislators only on an EXACT match:
  the same Open States ID, or the same committee name in the same state.
  Anything else stays on the state calendar but is not linked to a profile.
- Writes site/src/data/events.json for the website.

Open States data is public domain: https://open.pluralpolicy.com/data/
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(__file__))
from jurisdictions import STATES  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(ROOT, "pipeline", "cache", "events_raw.json")
DB = os.path.join(ROOT, "data", "ledger.sqlite")
OUT = os.path.join(ROOT, "site", "src", "data", "events.json")
API = "https://v3.openstates.org/events"
PAUSE = 6.5          # seconds between requests (free plan rate limit)
DAYS_BACK = 1        # keep yesterday's events, in case of time-zone edges
DAYS_AHEAD = 60
MIN_EVENTS = 3       # a state needs this many upcoming events to get a calendar page
MAX_PAGES = 15       # safety cap per state


# ---------------------------------------------------------------- fetching
def api_get(key: str, params: dict) -> dict:
    url = API + "?" + urllib.parse.urlencode(params, doseq=True)
    last = ""
    for attempt in range(5):
        req = urllib.request.Request(url, headers={"X-API-KEY": key, "User-Agent": "LawmakerLedger nightly"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code}"
            if e.code == 429:
                time.sleep(30 * (attempt + 1))
                continue
            if e.code >= 500:
                time.sleep(10)
                continue
            raise RuntimeError(f"{last}: {e.read().decode()[:200]}")
        except Exception as e:  # network hiccup
            last = str(e)
            time.sleep(10)
    raise RuntimeError(f"gave up after retries ({last})")


def fetch_all(key: str) -> dict:
    start = (dt.date.today() - dt.timedelta(days=DAYS_BACK)).isoformat()
    end = (dt.date.today() + dt.timedelta(days=DAYS_AHEAD)).isoformat()
    by_state, failed = {}, []
    for code in sorted(STATES):
        events, page = [], 1
        try:
            while page <= MAX_PAGES:
                data = api_get(key, {
                    "jurisdiction": code, "after": start, "before": end,
                    "per_page": 20, "page": page,
                    "include": ["participants", "agenda", "links", "sources"],
                })
                time.sleep(PAUSE)
                events.extend(data.get("results", []))
                if page >= data.get("pagination", {}).get("max_page", 1):
                    break
                page += 1
            by_state[code] = events
            print(f"{code}: {len(events)} events", flush=True)
        except RuntimeError as e:
            failed.append(code)
            print(f"{code}: FAILED {e}", flush=True)
    return {"fetched_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "window": [start, end], "states": by_state, "failed": failed}


# ---------------------------------------------------------------- shaping
def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def load_people_and_committees():
    con = sqlite3.connect(DB)
    people = {r[0]: {"state": r[1], "slug": r[2], "name": r[3]}
              for r in con.execute("SELECT id, state, slug, name FROM legislators")}
    committees, by_name = {}, {}
    for cid, state, name in con.execute("SELECT id, state, name FROM committees"):
        committees[cid] = {"state": state, "name": name}
        by_name.setdefault((state, norm(name)), []).append(cid)
    members = {}
    for cid, pid, role in con.execute("SELECT committee_id, legislator_id, role FROM memberships"):
        members.setdefault(cid, []).append((pid, role))
    return people, committees, by_name, members


def shape_event(e: dict, state: str, people, committees, by_name):
    start = e.get("start_date") or ""
    if not start:
        return None
    cmte_ids, person_ids, unmatched = [], [], []
    for p in e.get("participants", []) or []:
        eid = p.get("entity_id") or (p.get("organization") or {}).get("id") or (p.get("person") or {}).get("id")
        if p.get("entity_type") == "organization":
            if eid in committees:
                cmte_ids.append(eid)
            else:
                exact = by_name.get((state, norm(p.get("name"))), [])
                if len(exact) == 1:          # one exact name match in this state: safe
                    cmte_ids.append(exact[0])
                else:
                    unmatched.append(p.get("name"))
        elif p.get("entity_type") == "person" and eid in people:
            person_ids.append(eid)
    bills = []
    for item in e.get("agenda", []) or []:
        for ent in item.get("related_entities", []) or []:
            if ent.get("entity_type") == "bill":
                ident = ent.get("name") or (ent.get("bill") or {}).get("identifier")
                if ident and ident not in bills:
                    bills.append(ident)
    link = None
    for l in (e.get("links") or []) + (e.get("sources") or []):
        if l.get("url"):
            link = l["url"]
            break
    loc = e.get("location") or {}
    return {
        "id": e.get("id"),
        "name": (e.get("name") or "Legislative event").strip(),
        "start": start, "end": e.get("end_date") or "",
        "all_day": bool(e.get("all_day")),
        "status": e.get("status") or "",
        "classification": e.get("classification") or "",
        "location": (loc.get("name") or "").strip(),
        "description": (e.get("description") or "").strip()[:400],
        "committees": sorted(set(cmte_ids)),
        "committee_names": sorted({committees[c]["name"] for c in cmte_ids} | {u for u in unmatched if u}),
        "people": sorted(set(person_ids)),
        "bills": bills[:40],
        "url": link,
    }


def build(raw: dict) -> dict:
    people, committees, by_name, members = load_people_and_committees()
    today = dt.date.today().isoformat()
    out_states, by_person = {}, {}
    for state, events in raw.get("states", {}).items():
        shaped = []
        for e in events:
            s = shape_event(e, state, people, committees, by_name)
            if s and s["start"][:10] >= today and s["status"] != "cancelled":
                shaped.append(s)
        shaped.sort(key=lambda x: x["start"])
        # de-duplicate (same name + same start)
        seen, uniq = set(), []
        for s in shaped:
            k = (s["name"], s["start"])
            if k not in seen:
                seen.add(k)
                uniq.append(s)
        if len(uniq) < MIN_EVENTS:
            continue
        out_states[state] = uniq
        for s in uniq:
            targets = {pid: "participant" for pid in s["people"]}
            for cid in s["committees"]:
                for pid, role in members.get(cid, []):
                    if pid not in targets or "chair" in (role or "").lower():
                        targets[pid] = role or "member"
            for pid, role in targets.items():
                by_person.setdefault(pid, []).append({"id": s["id"], "role": role})
    return {"fetched_at": raw.get("fetched_at"), "window": raw.get("window"),
            "failed": raw.get("failed", []), "states": out_states, "by_person": by_person}


def main():
    key = os.environ.get("OPENSTATES_API_KEY")
    raw = None
    if key:
        try:
            fresh = fetch_all(key)
            # Only replace the cache if most states came back.
            if len(fresh["failed"]) <= 10:
                raw = fresh
                os.makedirs(os.path.dirname(CACHE), exist_ok=True)
                with open(CACHE, "w") as fh:
                    json.dump(raw, fh, separators=(",", ":"))
            else:
                print(f"Too many failures ({len(fresh['failed'])}); using the cached copy.")
        except Exception as e:
            print(f"Fetch failed: {e}; using the cached copy.")
    else:
        print("No OPENSTATES_API_KEY; using the cached copy.")
    if raw is None:
        if os.path.exists(CACHE):
            with open(CACHE) as fh:
                raw = json.load(fh)
        else:
            raw = {"states": {}, "failed": []}
    out = build(raw)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as fh:
        json.dump(out, fh, separators=(",", ":"), ensure_ascii=False)
    n = sum(len(v) for v in out["states"].values())
    print(f"Calendar: {n} upcoming events in {len(out['states'])} states; "
          f"{len(out['by_person'])} legislators linked to at least one event.")


if __name__ == "__main__":
    main()
