// Links to official financial disclosure statements, written by pipeline/fetch_disclosures.py.
const files = import.meta.glob('../data/disclosures/*.json', { eager: true, import: 'default' });
export const disclosures = Object.fromEntries(Object.values(files).map((d) => [d.state, d]));

export const disclosuresFor = (state, personId) => {
  const d = disclosures[state];
  if (!d) return null;
  return { source: d.source, fetchedAt: d.fetched_at, items: d.people?.[personId] || [] };
};
