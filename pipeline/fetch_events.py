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
# Feeds left out on purpose because they aren't legislative hearings.
# az: the feed is the Capitol building's general events calendar (checked 2026-12-02).
EXCLUDE = {"az"}


# The whole fetch gets at most this long. On 2026-12-05 the daily Open States allowance
# ran out and per-state retries ran for 6 hours, so GitHub killed the nightly job.
TIME_LIMIT = 20 * 60


class OutOfAllowance(RuntimeError):
    pass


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
                if attempt >= 1:  # still refused after a minute's wait: allowance used up
                    raise OutOfAllowance("Open States allowance used up (HTTP 429)")
                time.sleep(60)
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
    t0 = time.time()
    for n, code in enumerate(sorted(STATES)):
        if time.time() - t0 > TIME_LIMIT:
            rest = sorted(STATES)[n:]
            failed.extend(rest)
            print(f"Time limit reached; skipping {len(rest)} states (saved copy is kept).", flush=True)
            break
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
        except OutOfAllowance as e:
            rest = sorted(STATES)[n:]
            failed.extend(rest)
            print(f"{code}: {e}; skipping {len(rest)} states (saved copy is kept).", flush=True)
            break
        except RuntimeError as e:
            failed.append(code)
            print(f"{code}: FAILED {e}", flush=True)
    return {"fetched_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "window": [start, end], "states": by_state, "failed": failed}


# ---------------------------------------------------------------- shaping
from zoneinfo import ZoneInfo  # noqa: E402

# Time zone of each state capitol. Open States sends times in UTC; we show capitol time.
TZ = {
    "al": "America/Chicago", "ak": "America/Juneau", "az": "America/Phoenix", "ar": "America/Chicago",
    "ca": "America/Los_Angeles", "co": "America/Denver", "ct": "America/New_York", "de": "America/New_York",
    "dc": "America/New_York", "fl": "America/New_York", "ga": "America/New_York", "hi": "Pacific/Honolulu",
    "id": "America/Boise", "il": "America/Chicago", "in": "America/Indiana/Indianapolis", "ia": "America/Chicago",
    "ks": "America/Chicago", "ky": "America/New_York", "la": "America/Chicago", "me": "America/New_York",
    "md": "America/New_York", "ma": "America/New_York", "mi": "America/Detroit", "mn": "America/Chicago",
    "ms": "America/Chicago", "mo": "America/Chicago", "mt": "America/Denver", "ne": "America/Chicago",
    "nv": "America/Los_Angeles", "nh": "America/New_York", "nj": "America/New_York", "nm": "America/Denver",
    "ny": "America/New_York", "nc": "America/New_York", "nd": "America/Chicago", "oh": "America/New_York",
    "ok": "America/Chicago", "or": "America/Los_Angeles", "pa": "America/New_York", "pr": "America/Puerto_Rico",
    "ri": "America/New_York", "sc": "America/New_York", "sd": "America/Chicago", "tn": "America/Chicago",
    "tx": "America/Chicago", "ut": "America/Denver", "vt": "America/New_York", "va": "America/New_York",
    "wa": "America/Los_Angeles", "wv": "America/New_York", "wi": "America/Chicago", "wy": "America/Denver",
}


def to_local(iso: str, state: str, end_is_next_midnight: bool = False):
    """Return (local ISO string, has_time). Midnight timestamps mean 'date only'."""
    if not iso:
        return "", False
    if "T" not in iso and " " not in iso:
        return iso[:10], False
    try:
        t = dt.datetime.fromisoformat(iso.replace("Z", "+00:00").replace(" ", "T"))
    except ValueError:
        return iso[:10], False
    if t.tzinfo is None:
        return t.isoformat(timespec="minutes"), not (t.hour == 0 and t.minute == 0)
    if t.utcoffset() == dt.timedelta(0) and t.hour == 0 and t.minute == 0:
        return t.date().isoformat(), False          # a bare date stored as UTC midnight
    if t.utcoffset() == dt.timedelta(0) and t.hour == 12 and t.minute == 0 and end_is_next_midnight:
        return t.date().isoformat(), False          # all-day event stored as UTC noon
    local = t.astimezone(ZoneInfo(TZ.get(state, "America/New_York")))
    if local.hour == 0 and local.minute == 0:
        return local.date().isoformat(), False      # local midnight: no real time posted
    return local.isoformat(timespec="minutes"), True


def norm(s: str) -> str:
    s = (s or "").lower().replace("&", " and ")
    s = re.sub(r"==.*?==", " ", s)
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


CHAMBER_WORDS = {"house": "lower", "assembly": "lower", "senate": "upper", "joint": "joint"}


def base_name(name: str):
    """Strip the standard prefixes/suffixes legislatures put around a committee's name.
    Returns (chamber hint or None, core name)."""
    n = norm(name)
    hint = None
    words = n.split()
    while words and words[0] in set(CHAMBER_WORDS) | {"the", "interim", "standing", "select"}:
        if words[0] in CHAMBER_WORDS and hint is None:
            hint = CHAMBER_WORDS[words[0]]
        words = words[1:]
    n = " ".join(words)
    n = re.sub(r"^(committee|commission) on ", "", n)
    n = re.sub(r" (standing )?committee( meeting)?$", "", n)
    return hint, n.strip()


def load_people_and_committees():
    con = sqlite3.connect(DB)
    people = {r[0]: {"state": r[1], "slug": r[2], "name": r[3]}
              for r in con.execute("SELECT id, state, slug, name FROM legislators")}
    committees, by_name = {}, {}
    for cid, state, chamber, name in con.execute("SELECT id, state, chamber, name FROM committees"):
        committees[cid] = {"state": state, "name": name}
        by_name.setdefault(("full", state, norm(name)), []).append(cid)
        hint, core = base_name(name)
        by_name.setdefault(("core", state, core), []).append((cid, chamber or hint))
    members = {}
    for cid, pid, role in con.execute("SELECT committee_id, legislator_id, role FROM memberships"):
        members.setdefault(cid, []).append((pid, role))
    return people, committees, by_name, members


def match_committee(name, eid, state, committees, by_name):
    """Exact matches only: the official ID, the exact full name, or the exact core name
    (after removing House/Senate/Committee wording) when that is unique in the state
    and the chamber agrees. Returns None rather than guess."""
    if eid in committees:
        return eid
    full = by_name.get(("full", state, norm(name)), [])
    if len(full) == 1:
        return full[0]
    hint, core = base_name(name)
    if not core:
        return None
    cands = by_name.get(("core", state, core), [])
    if hint in ("lower", "upper"):
        cands = [c for c in cands if c[1] in (hint, None, "")]
    elif hint == "joint":
        cands = [c for c in cands if c[1] in ("legislature", "joint", None, "")] or cands
    ids = {c[0] for c in cands}
    return ids.pop() if len(ids) == 1 else None


def clean(text: str) -> str:
    text = re.sub(r"==.*?==", " ", text or "")
    text = re.sub(r"-\s*opens in a new tab", " ", text, flags=re.I)
    return re.sub(r"\s+", " ", text).strip(" -")


def shape_event(e: dict, state: str, people, committees, by_name):
    raw_end = e.get("end_date") or ""
    start, has_time = to_local(e.get("start_date") or "", state,
                               end_is_next_midnight=raw_end[11:16] == "00:00")
    if not start:
        return None
    end, _ = to_local(e.get("end_date") or "", state)
    cmte_ids, person_ids, unmatched = [], [], []
    for p in e.get("participants", []) or []:
        eid = p.get("entity_id") or (p.get("organization") or {}).get("id") or (p.get("person") or {}).get("id")
        if p.get("entity_type") in ("organization", "committee"):
            cid = match_committee(p.get("name"), eid, state, committees, by_name)
            if cid:
                cmte_ids.append(cid)
            else:
                nm = clean(p.get("name"))
                if len(nm) > 3 and nm.lower() not in ("house", "senate", "assembly", "joint"):
                    unmatched.append(nm)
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
        "name": clean(e.get("name")) or "Legislative event",
        "start": start, "end": end if has_time else "",
        "all_day": bool(e.get("all_day")) or not has_time,
        "status": e.get("status") or "",
        "classification": e.get("classification") or "",
        "location": clean(loc.get("name")),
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
        if state in EXCLUDE:
            continue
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
            # States that couldn't be refreshed keep their saved events.
            if fresh["failed"] and os.path.exists(CACHE):
                old = json.load(open(CACHE))
                kept = [c for c in fresh["failed"] if c in old.get("states", {})]
                for c in kept:
                    fresh["states"][c] = old["states"][c]
                fresh["failed"] = [c for c in fresh["failed"] if c not in kept]
                print(f"Kept saved events for {len(kept)} states not refreshed tonight.")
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
