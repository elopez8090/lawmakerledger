// Campaign money aggregates (no individual donors), written by pipeline/fetch_money.py.
const files = import.meta.glob('../data/money/*.json', { eager: true, import: 'default' });
export const money = Object.fromEntries(Object.values(files).map((d) => [d.state, d]));

export const hasMoney = (state) => Boolean(money[state]);
export const moneyFor = (state, personId) => {
  const m = money[state];
  if (!m) return null;
  return { cycle: m.cycle, fetchedAt: m.fetched_at, data: m.people?.[personId] || null };
};

export const usd = (n) => (n == null ? '—' : n.toLocaleString('en-US', { style: 'currency', currency: 'USD', maximumFractionDigits: 0 }));
export const GROUP_COLOR = {
  individuals: '#1f7a5a', unitemized: '#7cc8a4', businesses: '#2a6f97', pacs: '#d98e04', political: '#8a5a9e',
  unions: '#c2553a', associations: '#5d8a3a', self: '#7a7466', inkind: '#b9b2a2', other: '#9aa5a0',
};
