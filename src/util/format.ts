const nf = new Intl.NumberFormat('en-US');

export function formatPeople(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(n >= 10_000_000 ? 0 : 1)}M`;
  if (n >= 10_000) return `${Math.round(n / 1000)}k`;
  return nf.format(n);
}

export function formatMiles(mi: number): string {
  if (mi < 1) return '<1 mi';
  if (mi < 10) return `${mi.toFixed(1)} mi`;
  return `${nf.format(Math.round(mi))} mi`;
}

export function formatNumber(n: number): string {
  return nf.format(Math.round(n));
}

/** "LOS ANGELES-CITY, DEPT. OF WATER & POWER" -> "Los Angeles-City, Dept. of Water & Power" */
export function titleCase(s: string): string {
  // Names from the pipeline are already cased; only fix ALL-CAPS text.
  if (s !== s.toUpperCase()) return s;
  const small = new Set(['of', 'and', 'the', 'at', 'in', 'on', 'for', 'to', 'by', 'de', 'la']);
  const keepUpper = /^(?:[A-Z]{2}|[A-Z]?\d+[A-Z]*|II|III|IV|USA|US|MUD|WSC|PUD|PSD|WCID|SUD|CDP|LLC|INC|MWD|CRMWA|NYC|DWP|USAF|USN|ISD)$/;
  return s
    .toLowerCase()
    .split(/(\s+|-|\/)/)
    .map((w, i) => {
      if (!w.trim() || w === '-' || w === '/') return w;
      const up = w.toUpperCase();
      if (keepUpper.test(up.replace(/[.,]/g, ''))) return up;
      if (i > 0 && small.has(w)) return w;
      return w.charAt(0).toUpperCase() + w.slice(1);
    })
    .join('');
}

export function escapeHtml(s: string): string {
  return s.replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]!);
}
