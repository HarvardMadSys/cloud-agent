'use client';

import { useT } from '@/components/providers/LocaleProvider';

import { AdminNavigation } from './AdminNavigation';
import { ADMIN_PAGE, AdminPageHeader } from './AdminPageHeader';

export default function AdminNotFound() {
  const t = useT();
  return (
    <div className="min-w-0 flex-1 overflow-y-auto">
      <section className={ADMIN_PAGE}>
        <AdminPageHeader section={t('notFound.title')} description={t('notFound.body')} />
        <AdminNavigation current="notFound" />
      </section>
    </div>
  );
}
