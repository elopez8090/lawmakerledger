// Upcoming legislative events, written nightly by pipeline/fetch_events.py.
import data from '../data/events.json';

export const eventStates = data.states || {};
export const eventsFetchedAt = data.fetched_at || null;
const byId = {};
for (const [state, list] of Object.entries(eventStates)) for (const e of list) byId[e.id] = { ...e, state };

export const hasCalendar = (state) => Boolean(eventStates[state]?.length);

/** Upcoming events linked to a legislator (via their committees or as a named participant). */
export function eventsFor(personId, limit = 5) {
  const links = data.by_person?.[personId] || [];
  return links.map((l) => ({ ...byId[l.id], role: l.role })).filter((e) => e.id).sort((a, b) => a.start.localeCompare(b.start)).slice(0, limit);
}

export const countFor = (personId) => (data.by_person?.[personId] || []).length;

// Dates are shown exactly as the legislature published them (its local time),
// read straight from the text so nothing shifts across time zones.
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const DAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
export function parts(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2}))?/.exec(iso || '');
  if (!m) return null;
  const [, y, mo, d, h, mi] = m;
  const wd = new Date(Date.UTC(+y, +mo - 1, +d)).getUTCDay();
  let time = null;
  if (h !== undefined && !(h === '00' && mi === '00')) {
    const hh = +h % 12 || 12;
    time = `${hh}:${mi} ${+h < 12 ? 'a.m.' : 'p.m.'}`;
  }
  return { y: +y, mo: +mo, d: +d, day: DAYS[wd], month: MONTHS[+mo - 1], time, key: `${y}-${mo}-${d}` };
}
export const longDate = (iso) => { const p = parts(iso); return p ? `${p.day}, ${p.month} ${p.d}, ${p.y}` : ''; };
export const shortDate = (iso) => { const p = parts(iso); return p ? `${p.day}, ${p.month} ${p.d}` : ''; };
export const timeOf = (e) => (e.all_day ? 'All day' : parts(e.start)?.time || 'Time not posted');

export function groupByDay(list) {
  const out = [];
  for (const e of list) {
    const k = e.start.slice(0, 10);
    if (!out.length || out.at(-1).key !== k) out.push({ key: k, label: longDate(e.start), events: [] });
    out.at(-1).events.push(e);
  }
  return out;
}

export const kindLabel = (e) => {
  const c = (e.classification || '').toLowerCase();
  if (c.includes('floor') || /session/i.test(e.name)) return 'Floor session';
  if (c.includes('committee') || e.committees?.length || /committee|hearing/i.test(e.name)) return 'Committee hearing';
  return 'Meeting';
};
