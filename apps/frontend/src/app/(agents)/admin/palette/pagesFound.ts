import type { PaletteItem } from '@/components/features/admin/palette/Palette';
import { ADMIN_SECTION_GROUPS } from '@/components/features/admin/adminSections';
import { adminPagesEn } from '@/lib/i18n/dictionaries/adminPages';
import { adminPagesZhCN } from '@/lib/i18n/dictionaries/adminPages.zh-CN';

import { SEARCH_PLACES, WORDS_OF_TITLES } from '../settings/searchWords';
import { EXPECTED_SUBJECTS, subjectHref } from '../settings/subjects';
import { bestFirst, type Findable } from './bestFirst';

/** Found in both languages, whichever the site is in, as the settings are. */
export function wordsOfPage(key: string): string[] {
  const id = `adminPages.${key}` as keyof typeof adminPagesEn;
  return [adminPagesEn[id], adminPagesZhCN[id]].filter(Boolean);
}

const pageOf = (key: string, item: PaletteItem): Findable<PaletteItem> => ({
  item,
  names: [item.label],
  words: [item.kind ?? '', ...wordsOfPage(key)],
});

const SECTIONS = ADMIN_SECTION_GROUPS.flatMap(({ name, sections }) =>
  sections.map(({ key, label, href }) => pageOf(key, { label, href, kind: name, page: true })),
);

/** Pages that the sidebar does not list. */
const WITHIN = [
  pageOf('teams', { label: 'Teams', href: '/admin/users/teams', kind: 'Users' }),
  pageOf('announcements', {
    label: 'Announcements',
    href: '/admin/users/announcements',
    kind: 'Users',
  }),
];

/** Some have the title of a page, so each says that it is about settings. */
const SUBJECTS = EXPECTED_SUBJECTS.map(({ key, title }): Findable<PaletteItem> => {
  const href = subjectHref(key);
  return {
    item: { label: `${title} settings`, href, kind: 'Settings' },
    names: [`${title} settings`],
    words: [
      WORDS_OF_TITLES[title] ?? '',
      ...SEARCH_PLACES.filter((place) => place.href === href).map(({ words }) => words),
    ],
  };
});

/** Whether `href` is a whole page of the settings, which is found among the pages. */
export const isSettingsPage = (href: string) => SUBJECTS.some(({ item }) => item.href === href);

/** The pages of the sidebar while nothing is asked for, else those that `asked` finds. */
export function pagesFound(asked: string): PaletteItem[] {
  if (!asked) return SECTIONS.map(({ item }) => item);
  return bestFirst([...SECTIONS, ...WITHIN, ...SUBJECTS], asked);
}
