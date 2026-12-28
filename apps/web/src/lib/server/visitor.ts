import { createHmac } from 'node:crypto';

/** One IPv6 customer usually controls a whole /64, so only the first half counts. */
function network(address: string): string {
  const mapped = /^::ffff:(\d+\.\d+\.\d+\.\d+)$/i.exec(address);
  if (mapped) return mapped[1];
  if (!address.includes(':')) return address;
  const [head, tail = ''] = address.toLowerCase().split('%')[0].split('::');
  const start = head ? head.split(':') : [];
  const end = tail ? tail.split(':') : [];
  const groups = [...start, ...Array(Math.max(0, 8 - start.length - end.length)).fill('0'), ...end];
  return groups.slice(0, 4).map(group => group.replace(/^0+(?=.)/, '')).join(':');
}

/** What the API gets instead of the visitor's address: enough to count searches, useless the next day. */
export function visitorKey(address: string, now = new Date()): string {
  return createHmac('sha256', process.env.API_CONTENT_TOKEN || '').update(`visitor:${now.toISOString().slice(0, 10)}:${network(address)}`).digest('hex');
}
