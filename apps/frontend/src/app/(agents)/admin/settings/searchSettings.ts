// Which settings a search finds. It reads what is published about them and never a value.
import type { SettingField } from '@/components/features/admin/values/types';
import { idOf } from '@/components/features/admin/values/words';

import { hrefIn, type Catalogue, type Subject } from './catalogue';
import { SEARCH_PLACES, WORDS_OF_TITLES, type SearchPlace } from './searchWords';

export interface FoundSetting {
  field: SettingField;
  /** Its former name, where that is what the search named. */
  former?: string;
}
export type Place = Omit<SearchPlace, 'words'>;
export type Found = FoundSetting | { place: Place };

/** The words of `text`, for one search to compare with another. */
export const normal = (text: string) =>
  text
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, ' ')
    .trim();

/** 0 is the name itself, 1 a part of it, 2 anything else that is said of the setting. */
function rankIn(names: string[], more: string[], asked: string): number | null {
  const terms = asked.split(' ');
  const holds = (text: string) => terms.every((term) => text.includes(term));
  const called = names.map(normal);
  if (called.includes(asked)) return 0;
  if (called.some(holds)) return 1;
  return holds(normal([...names, ...more].join(' '))) ? 2 : null;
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

const namesOf = ({ label, former }: SettingField) => (former ? [label, former] : [label]);

function wordsOf(field: SettingField, around: string[] = []): string[] {
  const { key, description = '', searchWords = '', document } = field;
  const everywhere = document === 'servers' ? 'every server all servers' : '';
  return [key, description, searchWords, everywhere, ...around];
}

/** The former name of `field`, if the search names that and not the present one. */
const formerIn = ({ label, former }: SettingField, rank: number, asked: string) =>
  rank < 2 && rankIn([label], [], asked) === null ? former : undefined;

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
  for (const field of fields) {
    const rank = rankIn(namesOf(field), wordsOf(field, around.get(idOf(field))), asked);
    const shown = rank === null ? null : insteadOf(field);
    if (rank === null || !shown) continue;
    if (shown === field) add(idOf(field), rank, { field, former: formerIn(field, rank, asked) });
    else add(idOf(shown), 3, { field: shown });
  }
  const rows = new Set(fields);
  for (const field of published) {
    if (rows.has(field)) continue;
    // One without a row is in a form of its own, which its address opens.
    const { label, path } = field;
    const words = path.map((title) => `${title} ${WORDS_OF_TITLES[title] ?? ''}`);
    const rank = rankIn(namesOf(field), wordsOf(field, words), asked);
    const href = hrefIn({ subjects }, field);
    if (rank !== null) add(href, rank, { place: { label, path: path.join(' › '), href } });
  }
  for (const place of SEARCH_PLACES) {
    const rank = rankIn([place.label], [place.path, place.words], asked);
    if (rank !== null) add(place.href, rank, { place });
  }
  return [...found.values()].sort((a, b) => a.rank - b.rank).map(({ hit }) => hit);
}
