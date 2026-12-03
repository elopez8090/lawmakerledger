// Bills, sponsorships and roll-call votes for deep-data states,
// written nightly by pipeline/fetch_bills.py (site/src/data/records/{state}.json).
const files = import.meta.glob('../data/records/*.json', { eager: true, import: 'default' });
export const records = Object.fromEntries(Object.values(files).map((d) => [d.state, d]));

export const hasRecords = (state) => Boolean(records[state]);

const VOTE_LABEL = { Y: 'Yes', N: 'No', A: 'Absent', E: 'Excused', NV: 'Not voting', AB: 'Abstained', O: 'Other' };
const VOTE_TONE = { Y: 'yes', N: 'no' };
export const voteLabel = (o) => VOTE_LABEL[o] || o;
export const voteTone = (o) => VOTE_TONE[o] || 'other';

const chamberLabel = (state, org) => (org === 'upper' ? 'Senate' : org === 'lower' ? (state === 'ny' ? 'Assembly' : 'House') : org || '');

/** Everything a profile needs for one legislator, or null if there is no record. */
export function recordFor(state, personId) {
  const r = records[state];
  const p = r?.people?.[personId];
  if (!p) return null;
  const vote = ([vi, opt, wp]) => {
    const v = r.votes[vi];
    const b = r.bills[v.b];
    return { date: v.d, motion: v.m, chamber: chamberLabel(state, v.o), result: v.r, counts: v.c, source: v.src,
      opt, withParty: wp, bill: b };
  };
  return {
    summary: p.summary,
    complete: r.complete,
    updated: r.updated,
    sessions: r.sessions,
    totalBills: r.bills.length,
    votes: (limit) => (limit ? p.v.slice(0, limit) : p.v).map(vote),
    sponsored: (limit) => (limit ? p.sp.slice(0, limit) : p.sp).map((i) => r.bills[i]),
    cosponsoredCount: p.co.length,
  };
}

export const prettyDate = (d) => {
  if (!d) return '';
  const [y, m, day] = d.split('-').map(Number);
  return new Date(Date.UTC(y, m - 1, day)).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC' });
};
export const sentence = (s) => (s ? s.charAt(0).toUpperCase() + s.slice(1).toLowerCase() : '');
