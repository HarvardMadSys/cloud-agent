// Good news for Nimbo from where it is not: a sign-in kept in Settings or in a dialog, or GitHub
// connected on the page that it sends its owner back to. Whoever knows of it tells Nimbo, which
// hears of it on New task (`goodNews.ts` of its `sources/`), at once or as it comes back. It is in
// this page's memory alone, so another tab has none of it. Both ends of it load later than the
// page.
import { accountSession } from './accountResource';

export type NimboNews =
  /** The sign-in to a plan is kept for the owner's other tasks. */
  { kind: 'plan'; runtime: string; account: string } | { kind: 'github' };

/** News older than this is none. GitHub's is for the page its owner is on the way back to. */
export const FRESH_MS = { plan: 10 * 60_000, github: 30_000 } satisfies Record<
  NimboNews['kind'],
  number
>;

let latest: { news: NimboNews; at: number; session: number } | null = null;
const listeners = new Set<() => void>();

export function tellNimbo(news: NimboNews): void {
  latest = { news, at: Date.now(), session: accountSession() };
  for (const listener of [...listeners]) listener();
}

/** The news nobody has shown yet, for the account it happened to. */
export function newsForNimbo(): NimboNews | null {
  if (!latest || latest.session !== accountSession()) return null;
  return Date.now() - latest.at < FRESH_MS[latest.news.kind] ? latest.news : null;
}

/** It has been shown. */
export function newsShown(): void {
  latest = null;
}

export function onNimboNews(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
