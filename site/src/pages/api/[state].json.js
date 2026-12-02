// Small per-state file used by "Find my legislators" in the browser.
import { states, byState } from '../../lib/data.js';

export function getStaticPaths() {
  return states.map((s) => ({ params: { state: s.code } }));
}

export function GET({ params }) {
  const rows = byState[params.state].map((l) => ({
    n: l.name, s: l.slug, c: l.chamber, cn: l.chamber_name, d: l.district, p: l.party, ps: l.party_short, i: l.image,
  }));
  return new Response(JSON.stringify(rows), { headers: { 'Content-Type': 'application/json' } });
}
