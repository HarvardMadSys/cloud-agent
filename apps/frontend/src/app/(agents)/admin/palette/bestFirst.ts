import { normal, RANK, rankIn } from '../settings/searchSettings';

/** How many results a group of the console's search has at most. */
export const FOUND = 6;

export interface Findable<Item> {
  item: Item;
  names: string[];
  /** What else it is found by. */
  words: string[];
}

/** The items that hold every word of `asked`, those first whose name is it or begins with it. */
export function bestFirst<Item>(all: Findable<Item>[], asked: string): Item[] {
  const words = normal(asked);
  if (!words) return [];
  return all
    .map(({ item, names, words: more }) => ({ item, rank: rankIn(names, more, words) }))
    .filter((one): one is { item: Item; rank: number } => one.rank !== null)
    .sort((one, two) => one.rank - two.rank)
    .slice(0, FOUND)
    .map(({ item }) => item);
}

/** Whether `asked` is one of `names` or begins words of it, and is not only inside of one. */
export function isNamed(names: (string | undefined)[], asked: string): boolean {
  const words = normal(asked);
  if (!words) return false;
  const rank = rankIn(
    names.map((name) => name ?? ''),
    [],
    words,
  );
  return rank !== null && rank <= RANK.begins;
}
