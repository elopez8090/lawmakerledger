// Campaign money aggregates (no individual donors), written by pipeline/fetch_money.py.
const files = import.meta.glob('../data/money/*.json', { eager: true, import: 'default' });
export const money = Object.fromEntries(Object.values(files).map((d) => [d.state, d]));

export const hasMoney = (state) => Boolean(money[state]);
// Wording and links that differ by state.
const ABOUT = {
  ny: {
    agency: 'Board of Elections',
    sourceUrl: 'https://publicreporting.elections.ny.gov/',
    sourceName: 'Board of Elections public reporting site',
    accountWord: 'committee',
    bandsTitle: 'Size of individual gifts',
    bandsNote: 'Itemized contributions from individuals, by amount of each gift.',
    noMatch: "We haven't confirmed which campaign committee belongs to NAME, so no totals are shown rather than a guess. Committee names don't always include the candidate's name; we review these by hand.",
  },
  fl: {
    agency: 'Division of Elections',
    sourceUrl: 'https://dos.elections.myflorida.com/campaign-finance/contributions/',
    sourceName: 'Division of Elections campaign finance database',
    accountWord: 'account',
    bandsTitle: 'Size of gifts not from named organizations',
    bandsNote: "Florida's data doesn't mark whether a contributor is a person or an organization, so these are all gifts from contributors we don't name.",
    noMatch: "We didn't find contributions in 2025–2026 to a campaign account for NAME's current seat in the Division of Elections database, so no totals are shown. Legislators who aren't seeking this seat again often have none. If we've missed an account, please let us know.",
    note: 'Counts contributions to the candidate account for this seat only. Political committees a legislator may lead are not included, because state records do not link them to the candidate. Loans are not counted as contributions.',
  },
};

export const moneyFor = (state, personId) => {
  const m = money[state];
  if (!m) return null;
  return { state, cycle: m.cycle, fetchedAt: m.fetched_at, data: m.people?.[personId] || null, about: ABOUT[state] || ABOUT.ny };
};

export const usd = (n) => (n == null ? '—' : n.toLocaleString('en-US', { style: 'currency', currency: 'USD', maximumFractionDigits: 0 }));
export const GROUP_COLOR = {
  individuals: '#1f7a5a', unitemized: '#7cc8a4', businesses: '#2a6f97', pacs: '#d98e04', political: '#8a5a9e',
  unions: '#c2553a', associations: '#5d8a3a', self: '#7a7466', inkind: '#b9b2a2', other: '#9aa5a0',
  others: '#1f7a5a',
};
