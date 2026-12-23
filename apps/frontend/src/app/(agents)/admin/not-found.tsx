'use client';

import { useT } from '@/components/providers/LocaleProvider';
import { PageHeader } from '@/components/ui/PageHeader';

import { AdminPage } from './AdminPage';

export default function AdminNotFound() {
  const t = useT();
  return (
    <AdminPage section="notFound" translated>
      <PageHeader oneLine title={t('notFound.title')} description={t('notFound.body')} />
    </AdminPage>
  );
}
