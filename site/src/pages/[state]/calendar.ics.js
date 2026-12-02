// Subscribable calendar feed (iCalendar) for a state's upcoming hearings and sessions.
import { stateByCode } from '../../lib/data.js';
import { eventStates, parts } from '../../lib/events.js';

export function getStaticPaths() {
  return Object.keys(eventStates).map((state) => ({ params: { state } }));
}

// Escape text and fold long lines as the iCalendar format requires.
const esc = (s) => String(s || '').replace(/\\/g, '\\\\').replace(/;/g, '\\;').replace(/,/g, '\\,').replace(/\r?\n/g, '\\n');
const fold = (line) => line.length <= 74 ? line : line.match(/.{1,74}/g).join('\r\n ');
const pad = (n) => String(n).padStart(2, '0');

function when(e) {
  const p = parts(e.start);
  const date = `${p.y}${pad(p.mo)}${pad(p.d)}`;
  const m = /T(\d{2}):(\d{2})(?::(\d{2}))?([+-]\d{2}):?(\d{2})|Z$/.exec(e.start);
  if (e.all_day || !p.time) {
    const next = new Date(Date.UTC(p.y, p.mo - 1, p.d + 1));
    return [`DTSTART;VALUE=DATE:${date}`, `DTEND;VALUE=DATE:${next.getUTCFullYear()}${pad(next.getUTCMonth() + 1)}${pad(next.getUTCDate())}`];
  }
  if (m) {
    // Has a UTC offset: convert to UTC so every calendar app shows the right time.
    const start = new Date(e.start.replace(' ', 'T'));
    const end = e.end && /T\d{2}:/.test(e.end) ? new Date(e.end.replace(' ', 'T')) : new Date(start.getTime() + 60 * 60 * 1000);
    const z = (d) => d.toISOString().replace(/[-:]/g, '').replace(/\.\d{3}/, '');
    return [`DTSTART:${z(start)}`, `DTEND:${z(end)}`];
  }
  // No offset given: "floating" local time, which calendar apps show as written.
  const t = /[T ](\d{2}):(\d{2})/.exec(e.start);
  return [`DTSTART:${date}T${t[1]}${t[2]}00`];
}

export function GET({ params, site }) {
  const st = stateByCode[params.state];
  const stamp = new Date().toISOString().replace(/[-:]/g, '').replace(/\.\d{3}/, '');
  const lines = [
    'BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//LawmakerLedger//State legislative calendars//EN',
    'CALSCALE:GREGORIAN', 'METHOD:PUBLISH', `X-WR-CALNAME:${esc(st.name + ' Legislature (LawmakerLedger)')}`,
    'X-PUBLISHED-TTL:PT12H', 'REFRESH-INTERVAL;VALUE=DURATION:PT12H',
  ];
  for (const e of eventStates[params.state]) {
    const desc = [e.committee_names?.join(', '), e.bills?.length ? `Bills: ${e.bills.join(', ')}` : '', e.url ? `Official page: ${e.url}` : '',
      `More: ${new URL(`/${params.state}/calendar/`, site).href}`].filter(Boolean).join('\n');
    lines.push('BEGIN:VEVENT', `UID:${esc(e.id)}@lawmakerledger.com`, `DTSTAMP:${stamp}`, ...when(e),
      `SUMMARY:${esc(e.name)}`, e.location ? `LOCATION:${esc(e.location)}` : '', `DESCRIPTION:${esc(desc)}`,
      e.url ? `URL:${e.url}` : '', e.status === 'tentative' ? 'STATUS:TENTATIVE' : 'STATUS:CONFIRMED', 'END:VEVENT');
  }
  lines.push('END:VCALENDAR');
  return new Response(lines.filter(Boolean).map(fold).join('\r\n') + '\r\n', { headers: { 'Content-Type': 'text/calendar; charset=utf-8' } });
}
