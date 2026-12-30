/**
 * What Nimbo remembers of an account in this browser, so that it says some lines only once: times
 * and numbers, nothing the reader wrote.
 */
export interface NimboSeen {
  /** The last visit to New task (epoch milliseconds), noted at most once an hour. */
  visit?: number;
  /** It has said who it is. */
  hello?: true;
  /** The night of its last late-night line, as a local date. */
  late?: string;
  /** The year of its last New Year line. */
  newYear?: number;
  /** The highest number of tasks it has cheered, or that was passed before it started to. */
  milestone?: number;
  /** It has said where it keeps its tricks. */
  tricks?: true;
  /** The plans, by their agents, of which it has said that the sign-in is kept. */
  plans?: readonly string[];
}

const NOTHING: NimboSeen = {};

function parse(saved: string | null): NimboSeen {
  if (saved === null) return NOTHING;
  try {
    const { visit, hello, late, newYear, milestone, tricks, plans } = JSON.parse(saved) ?? {};
    return {
      ...(Number.isFinite(visit) && { visit }),
      ...(hello === true && { hello }),
      ...(typeof late === 'string' && { late }),
      ...(Number.isFinite(newYear) && { newYear }),
      ...(Number.isFinite(milestone) && { milestone }),
      ...(tricks === true && { tricks }),
      ...(Array.isArray(plans) && { plans: plans.filter((plan) => typeof plan === 'string') }),
    };
  } catch {
    return NOTHING;
  }
}

export const seenStorageKey = (account: string) =>
  `agents.nimbo.seen.${encodeURIComponent(account)}`;

/**
 * Changes what Nimbo remembers of `account`; a `change` that returns what it was given stores
 * nothing. It is read as it is changed, so that one tab does not undo what another noted, and
 * nothing is drawn again for it. In a browser that keeps nothing `change` is not called: what
 * could not be remembered would be said at every visit.
 */
export function noteSeen(account: string | undefined, change: (seen: NimboSeen) => NimboSeen) {
  if (account === undefined) return;
  const key = seenStorageKey(account);
  try {
    const saved = window.localStorage.getItem(key);
    // Whether it can be written is found out first.
    window.localStorage.setItem(key, saved ?? '{}');
    const seen = parse(saved);
    const next = change(seen);
    if (next !== seen) window.localStorage.setItem(key, JSON.stringify(next));
  } catch {
    // Nothing kept, nothing said.
  }
}

/**
 * What Nimbo remembers of `account`, or null in a browser that keeps nothing, or with no account:
 * there it says none of the lines it would have to remember.
 */
export function recallSeen(account: string | undefined): NimboSeen | null {
  let seen: NimboSeen | null = null;
  noteSeen(account, (kept) => (seen = kept));
  return seen;
}

/** One of `lines`, so that a line said on many visits is not the same each time. */
export const oneOf = <T>(lines: readonly T[]): T =>
  lines[Math.min(lines.length - 1, Math.floor(Math.random() * lines.length))]!;
