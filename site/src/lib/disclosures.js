// Links to official financial disclosure statements (and, where e-filed, the net worth as stated),
// written by pipeline/fetch_disclosures*.py.
const files = import.meta.glob('../data/disclosures/*.json', { eager: true, import: 'default' });
export const disclosures = Object.fromEntries(Object.values(files).map((d) => [d.state, d]));

const ABOUT = {
  ny: {
    agency: 'NYS Commission on Ethics and Lobbying in Government',
    intro: (s) => `Each year, ${s} legislators file a statement listing outside jobs and income sources, businesses, investments, real estate and debts. These are the official copies posted by the state's ethics commission, most of them scanned paper forms. Each covers the calendar year shown.`,
  },
  fl: {
    agency: 'Florida Commission on Ethics',
    intro: (s) => `Each year by July 1, ${s} legislators file a Full and Public Disclosure of Financial Interests (Form 6) covering the previous calendar year: net worth, assets and debts over $1,000, and sources of income. Net worth is shown exactly as each legislator stated it; open a filing for the full details.`,
  },
};

export const disclosuresFor = (state, personId) => {
  const d = disclosures[state];
  if (!d) return null;
  return { state, source: d.source, fetchedAt: d.fetched_at, items: d.people?.[personId] || [], ...(ABOUT[state] || {}) };
};
