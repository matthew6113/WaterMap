import { config } from '../config';

const cache = new Map<string, Promise<unknown>>();

export class NotFoundError extends Error {}

/** Fetch a JSON file under the data base URL (memoized). */
export function getJson<T>(path: string): Promise<T> {
  const url = new URL(path, new URL(config.dataBase, location.href)).toString();
  let p = cache.get(url) as Promise<T> | undefined;
  if (!p) {
    p = fetch(url).then(async (r) => {
      if (r.status === 404) throw new NotFoundError(path);
      if (!r.ok) throw new Error(`${r.status} fetching ${path}`);
      return (await r.json()) as T;
    });
    p.catch(() => cache.delete(url));
    cache.set(url, p);
  }
  return p;
}

export async function getBinary(path: string): Promise<ArrayBuffer> {
  const url = new URL(path, new URL(config.dataBase, location.href)).toString();
  const r = await fetch(url);
  if (!r.ok) throw new Error(`${r.status} fetching ${path}`);
  return r.arrayBuffer();
}

export function dataUrl(path: string): string {
  return new URL(path, new URL(config.dataBase, location.href)).toString();
}
