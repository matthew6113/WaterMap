import type { LngLat, PlaceRow } from '../types/data';
import { escapeHtml } from '../util/format';
import { lookupZip, parseQuery, searchPlaces } from './indexes';

export interface SearchResult {
  at: LngLat;
  label: string;
}

/** The floating search pill: ZIP codes, "lat, lon", or place names with suggestions. */
export class SearchBox {
  private readonly input: HTMLInputElement;
  private readonly list: HTMLUListElement;
  private readonly status: HTMLElement;
  private suggestions: PlaceRow[] = [];
  private active = -1;
  private seq = 0;

  constructor(
    root: HTMLElement,
    private readonly onResult: (r: SearchResult) => void,
  ) {
    this.input = root.querySelector('input')!;
    this.list = root.querySelector('ul')!;
    this.status = root.querySelector('[data-status]')!;
    const form = root.querySelector('form')!;
    form.addEventListener('submit', (e) => {
      e.preventDefault();
      void this.submit();
    });
    this.input.addEventListener('input', () => void this.suggest());
    this.input.addEventListener('keydown', (e) => this.onKey(e));
    this.input.addEventListener('blur', () => setTimeout(() => this.close(), 150));
    this.list.addEventListener('mousedown', (e) => {
      const li = (e.target as HTMLElement).closest('li');
      if (!li) return;
      e.preventDefault();
      this.choose(Number(li.dataset.i));
    });
    root.querySelector('[data-locate]')?.addEventListener('click', () => this.locate());
  }

  setValue(text: string): void {
    this.input.value = text;
  }

  private say(msg: string): void {
    this.status.textContent = msg;
    this.status.hidden = !msg;
  }

  private async suggest(): Promise<void> {
    const q = parseQuery(this.input.value);
    const seq = ++this.seq;
    this.say('');
    if (!q || q.kind !== 'place') return this.close();
    const rows = await searchPlaces(q.text).catch(() => []);
    if (seq !== this.seq) return;
    this.suggestions = rows;
    this.active = -1;
    this.render();
  }

  private render(): void {
    if (!this.suggestions.length) return this.close();
    this.list.innerHTML = this.suggestions
      .map(
        (r, i) =>
          `<li role="option" data-i="${i}" aria-selected="${i === this.active}">` +
          `<span>${escapeHtml(r[0])}</span><span class="muted">${r[1]}</span></li>`,
      )
      .join('');
    this.list.hidden = false;
    this.input.setAttribute('aria-expanded', 'true');
  }

  private close(): void {
    this.list.hidden = true;
    this.input.setAttribute('aria-expanded', 'false');
  }

  private onKey(e: KeyboardEvent): void {
    if (this.list.hidden) return;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      const n = this.suggestions.length;
      this.active = (this.active + (e.key === 'ArrowDown' ? 1 : n - 1)) % n;
      this.render();
    } else if (e.key === 'Escape') {
      this.close();
    } else if (e.key === 'Enter' && this.active >= 0) {
      e.preventDefault();
      this.choose(this.active);
    }
  }

  private choose(i: number): void {
    const r = this.suggestions[i];
    if (!r) return;
    this.input.value = `${r[0]}, ${r[1]}`;
    this.close();
    this.onResult({ at: [r[2], r[3]], label: `${r[0]}, ${r[1]}` });
  }

  async submit(): Promise<void> {
    const q = parseQuery(this.input.value);
    if (!q) return;
    this.close();
    if (q.kind === 'zip') {
      const at = await lookupZip(q.zip).catch(() => undefined);
      if (!at) return this.say(`We couldn't find ZIP code ${q.zip}.`);
      this.say('');
      this.onResult({ at, label: q.zip });
    } else if (q.kind === 'coords') {
      this.onResult({ at: q.at, label: `${q.at[1].toFixed(3)}, ${q.at[0].toFixed(3)}` });
    } else {
      const rows = this.suggestions.length ? this.suggestions : await searchPlaces(q.text).catch(() => []);
      if (!rows.length) return this.say('Try a ZIP code, or a US city or town name.');
      this.suggestions = rows;
      this.choose(0);
    }
  }

  private locate(): void {
    if (!navigator.geolocation) return this.say('Your browser does not share location.');
    this.say('Finding you…');
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        this.say('');
        this.input.value = 'My location';
        this.onResult({ at: [pos.coords.longitude, pos.coords.latitude], label: 'My location' });
      },
      () => this.say('Location unavailable. Try a ZIP code instead.'),
      { enableHighAccuracy: false, timeout: 10_000, maximumAge: 600_000 },
    );
  }
}
