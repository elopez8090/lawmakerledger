// Loads the JSON files written by pipeline/build_db.py and offers helpers.
import legislators from '../data/legislators.json';
import states from '../data/states.json';
import meta from '../data/meta.json';

export { legislators, states, meta };

export const stateByCode = Object.fromEntries(states.map((s) => [s.code, s]));

export const byState = legislators.reduce((acc, l) => {
  (acc[l.state] ||= []).push(l);
  return acc;
}, {});

// Natural sort so "District 2" comes before "District 10".
const collator = new Intl.Collator('en', { numeric: true, sensitivity: 'base' });
export const byDistrict = (a, b) => collator.compare(a.district, b.district) || collator.compare(a.family_name || a.name, b.family_name || b.name);

export function districtLabel(l) {
  const d = l.district;
  if (/^\d+$/.test(d)) return `District ${d}`;
  if (/^at-large$/i.test(d) || /^ward/i.test(d) || /district/i.test(d)) return d;
  return `${d} District`;
}

export function seatLabel(l) {
  const st = stateByCode[l.state].name;
  if (l.chamber === 'legislature') return `${st} ${l.chamber_name}, ${districtLabel(l)}`;
  return `${st} ${l.chamber_name}, ${districtLabel(l)}`;
}

export const partyClass = (p) => ({ D: 'dem', R: 'rep' }[p] || 'oth');

export function yearsSince(date) {
  if (!date) return null;
  const start = new Date(date);
  return Math.max(0, Math.floor((Date.now() - start.getTime()) / (365.25 * 864e5)));
}

export const formatDate = (iso) =>
  iso ? new Date(iso + (iso.length === 10 ? 'T12:00:00Z' : '')).toLocaleDateString('en-US', { year: 'numeric', month: 'long', day: 'numeric', timeZone: 'UTC' }) : '';

export const updatedLabel = formatDate(meta.data_updated);

export function partyCounts(list) {
  const c = {};
  for (const l of list) c[l.party] = (c[l.party] || 0) + 1;
  return Object.entries(c).sort((a, b) => b[1] - a[1]);
}

export function legislatorUrl(l) {
  return `/${l.state}/${l.slug}/`;
}
