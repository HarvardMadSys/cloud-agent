import { normal } from '../settings/searchSettings';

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
  const terms = normal(asked).split(' ').filter(Boolean);
  if (!terms.length) return [];
  const holds = (text: string, before = '') =>
    terms.every((term) => ` ${text}`.includes(before + term));
  const rank = ({ names, words }: Findable<Item>) => {
    const called = names.map(normal);
    if (called.includes(terms.join(' '))) return 0;
    if (called.some((name) => holds(name, ' '))) return 1;
    if (called.some((name) => holds(name))) return 2;
    return holds([...called, ...words.map(normal)].join(' ')) ? 3 : null;
  };
  return all
    .map((one) => ({ item: one.item, rank: rank(one) }))
    .filter((one): one is { item: Item; rank: number } => one.rank !== null)
    .sort((one, two) => one.rank - two.rank)
    .slice(0, FOUND)
    .map(({ item }) => item);
}
