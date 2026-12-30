import { dateTime, timeTitle } from '@/components/features/admin/dates';
import { number } from '../shared';

/** One line of "Needs attention": one thing, said once, and the button that leads to it. */
export type AttentionItem = Line &
  (Lead | { action?: never; href?: never; external?: never; opens?: never });

interface Line {
  key: string;
  tone: 'info' | 'warning' | 'error';
  text: string;
  /** What is known beside it, such as whose or since when. */
  detail?: string;
  /** What it leaves out, in one line or several: over it, and with the focus on its button. */
  hint?: string;
}

/** Left out of the line that counts the rest of those above it. */
interface Lead {
  action: 'Review' | 'Open' | 'Set up';
  href: string;
  /** Which one it opens, for the button's name, where `text` does not say. */
  opens?: string;
  /** The link leaves the app. */
  external?: boolean;
}

/** How many names a line has room for before it counts the rest. */
const NAMED = 3;

/** "maple, elm, oak and 2 more". `total` is how many there are, where not all are named here. */
export function namesOf(names: string[], total = names.length): string {
  const shown = names.slice(0, NAMED);
  const rest = total - shown.length;
  return rest > 0 ? `${shown.join(', ')} and ${number(rest)} more` : shown.join(', ');
}

/** An instant as every hover of the console has it, but once where the reader's time is UTC. */
export function whenExactly(value: string | null | undefined): string {
  return [...new Set(timeTitle(value)?.split('\n'))].join('\n');
}

export const countedOver = ({ since, until }: { since: string; until: string }) =>
  `from ${dateTime(since)} to ${dateTime(until)}`;

/** One line each while they are few, else one for them all. */
export function oneOrAll<T>(
  things: T[],
  each: (thing: T) => AttentionItem,
  all: (things: T[]) => AttentionItem,
): AttentionItem[] {
  return things.length > NAMED ? [all(things)] : things.map(each);
}
