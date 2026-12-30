'use client';

// Admin → Users holds the people, one row per account, their teams, and what
// was mailed to them. Each is its own address, so a link opens either directly.
// They are underlined tabs under the page head, which holds a view's own tools.

import { useLocale } from '@/components/providers/LocaleProvider';
import type { TranslationKey } from '@/lib/i18n/translate';

const VIEWS: {
  value: 'people' | 'teams' | 'announcements';
  label: TranslationKey;
  href: string;
}[] = [
  { value: 'people', label: 'adminAccounts.view.people', href: '/admin/users' },
  { value: 'teams', label: 'adminAccounts.view.teams', href: '/admin/users/teams' },
  { value: 'announcements', label: 'adminAccounts.mail.title', href: '/admin/users/announcements' },
];

type View = (typeof VIEWS)[number]['value'];

/** The tabs as `ListHead` takes them. */
export function useUsersTabs(current: View) {
  const { t } = useLocale();
  return {
    label: t('adminAccounts.views'),
    items: VIEWS.map((view) => ({ ...view, label: t(view.label) })),
    current,
  };
}
