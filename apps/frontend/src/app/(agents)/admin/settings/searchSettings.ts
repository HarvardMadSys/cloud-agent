// Which settings a search finds. It reads what is published about them and never a value.
import type { SettingField } from '@/components/features/admin/values/types';
import { idOf } from '@/components/features/admin/values/words';
import { amountSizes } from '@/lib/amounts';

import { hrefIn, type Catalogue, type Subject } from './catalogue';
import { SEARCH_PLACES, WORDS_OF_TITLES, type SearchPlace } from './searchWords';

export interface FoundSetting {
  field: SettingField;
  /** Its former name, where that is what the search named. */
  former?: string;
}
export type Place = Pick<SearchPlace, 'label' | 'path' | 'href'>;
export type Found = FoundSetting | { place: Place };

/**
 * The words of `text`, for one search to compare with another. `_` and `%` are letters of them: the
 * ids of settings, variables and emails have them, and a search for one means that one.
 */
export const normal = (text: string) =>
  text
    .toLowerCase()
    .replace(/[^\p{L}\p{N}_%]+/gu, ' ')
    .trim();

/** How well something is found. One that is shown in place of what was found comes after these. */
export const RANK = { name: 0, begins: 1, inside: 2, said: 3, instead: 4 } as const;

/**
 * How `names`, or `more` that is said of the same thing, have every word of `asked`, which is
 * `normal`: as the name itself, as beginnings of words of a name, inside one, or anywhere at all.
 */
export function rankIn(names: string[], more: string[], asked: string): number | null {
  const terms = asked.split(' ');
  const called = names.map(normal);
  if (called.includes(asked)) return RANK.name;
  const begins = (name: string) =>
    terms.every((term) => ` ${name}`.includes(` ${term}`) || name.includes(`_${term}`));
  if (called.some(begins)) return RANK.begins;
  const holds = (text: string) => terms.every((term) => text.includes(term));
  if (called.some(holds)) return RANK.inside;
  return holds(normal([...names, ...more].join(' '))) ? RANK.said : null;
}

function wordsAround(subject: Subject): Map<string, string[]> {
  const words = new Map<string, string[]>();
  const add = (groups: Subject['groups'], more: string[]) => {
    for (const { title, fields } of groups)
      for (const field of fields)
        words.set(idOf(field), [
          subject.title,
          subject.section,
          title,
          ...more,
          WORDS_OF_TITLES[subject.title] ?? '',
          WORDS_OF_TITLES[title] ?? '',
        ]);
  };
  add(subject.groups, []);
  add(subject.advanced, ['advanced']);
  return words;
}

const wordsOfTitle = (title: string) => `${title} ${WORDS_OF_TITLES[title] ?? ''}`;

const namesOf = ({ label, former }: SettingField) => (former ? [label, former] : [label]);

/** What people write for a unit, by a name that `amountSizes` has for it: a word, or `4GB`. */
const UNITS = Object.entries({ GiB: '[KMGT]i?B', cores: 'cores?|v?CPUs?' }).map(
  ([name, written]) => ({
    name,
    pattern: new RegExp(
      `(?:^|[^\\p{L}\\p{N}_])(?:[\\d.,]+\\s*)?(?:${written})(?![\\p{L}\\p{N}_])`,
      'iu',
    ),
  }),
);

function wordsOf(field: SettingField, around: string[] = []): string[] {
  const { key, description = '', searchWords = '', document } = field;
  const everywhere = document === 'servers' ? 'every server all servers' : '';
  return [key, description, searchWords, everywhere, ...around];
}

/**
 * How well `query` finds `field`. One that names a unit, such as "4 GB memory", finds what has that
 * unit or says it, whatever the value is. A unit inside a word is none: "MB" is not in "number".
 */
function rankOf(field: SettingField, words: string[], query: string): number | null {
  const names = namesOf(field);
  const unit = UNITS.find(({ pattern }) => pattern.test(query));
  if (!unit) return rankIn(names, words, normal(query));
  const named = rankIn(names, [], normal(query));
  if (named !== null && named < RANK.inside) return named;
  const said = [...names, ...words];
  const has =
    amountSizes(field.unit).some(({ name }) => name === unit.name) ||
    unit.pattern.test(said.join(' '));
  return has ? rankIn([], said, normal(query.replace(unit.pattern, ' '))) : null;
}

/** The former name of `field`, if the search names that and not the present one. */
const formerIn = ({ label, former }: SettingField, rank: number, asked: string) =>
  rank < RANK.said && rankIn([label], [], asked) === null ? former : undefined;

/**
 * What `query` finds, by the present name, the former one, the id, the place or the description.
 * The setting it names comes first. `insteadOf` answers the setting to show for one: itself while
 * it applies, else the one that has to be changed first, or null.
 */
export function findSettings(
  { subjects, fields, published }: Pick<Catalogue, 'subjects' | 'fields' | 'published'>,
  query: string,
  insteadOf: (field: SettingField) => SettingField | null,
): Found[] {
  const asked = normal(query);
  if (!asked) return [];
  const around = new Map(subjects.flatMap((subject) => [...wordsAround(subject)]));
  const found = new Map<string, { rank: number; hit: Found }>();
  const add = (id: string, rank: number, hit: Found) => {
    const before = found.get(id);
    if (!before || rank < before.rank) found.set(id, { rank, hit });
  };
  const rows = new Set(fields);
  for (const field of published) {
    const words = around.get(idOf(field)) ?? field.path.map(wordsOfTitle);
    const rank = rankOf(field, wordsOf(field, words), query);
    const shown = rank === null ? null : insteadOf(field);
    if (rank === null || !shown) continue;
    const own = shown === field;
    if (rows.has(shown)) {
      const former = own ? formerIn(field, rank, asked) : undefined;
      add(idOf(shown), own ? rank : RANK.instead, { field: shown, former });
    } else {
      // One without a row is in a form of its own, which its address opens.
      const { label, path } = shown;
      const href = hrefIn({ subjects }, shown);
      add(href, own ? rank : RANK.instead, { place: { label, path: path.join(' › '), href } });
    }
  }
  // COMPAT(remove-after=2027-01-31): a control plane of before 2026-12-30 does not publish the
  // settings that have a form. Their names then find the form.
  const documents = new Set(published.map(({ document }) => document));
  for (const { words, settings, ...place } of SEARCH_PLACES) {
    const inForm = settings && !documents.has(settings.of) ? settings.words : '';
    const rank = rankIn([place.label], [place.path, words, inForm], asked);
    if (rank !== null) add(place.href, rank, { place });
  }
  return [...found.values()].sort((a, b) => a.rank - b.rank).map(({ hit }) => hit);
}
