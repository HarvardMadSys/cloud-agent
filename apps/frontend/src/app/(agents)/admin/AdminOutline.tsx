'use client';

import { adminSectionAt } from '@/components/features/admin/adminSections';
import { useLocale } from '@/components/providers';
import { Bone } from '@/components/ui/Bone';
import { PageHeader } from '@/components/ui/PageHeader';
import { LOCALE_HTML_LANG } from '@/lib/i18n/locales';
import { Waiting } from '../OutlineWaiting';
import { ADMIN_COLUMN } from './adminColumn';
import { useAdminTitle } from './useAdminTitle';

/** An admin page from the click until its route is here: its heading over an outline. */
export function AdminOutline({ path }: { path: string }) {
  const { locale, t } = useLocale();
  const section = adminSectionAt(path);
  const key = section?.key ?? 'overview';
  useAdminTitle(key);
  // Users is the one page of the console whose own words are translated.
  const translated = key === 'users';
  return (
    <div
      lang={translated ? LOCALE_HTML_LANG[locale] : 'en'}
      className="admin-canvas flex min-h-full min-w-0 flex-col"
    >
      <div className="min-w-0 flex-1">
        <section className={ADMIN_COLUMN}>
          <PageHeader title={translated ? t('adminAccounts.section') : (section?.label ?? '')} />
          <Waiting name={`admin:${key}`}>
            <div className="mt-6 space-y-2">
              {[0, 1, 2, 3].map((row) => (
                <Bone key={row} className="h-7" />
              ))}
            </div>
          </Waiting>
        </section>
      </div>
    </div>
  );
}
