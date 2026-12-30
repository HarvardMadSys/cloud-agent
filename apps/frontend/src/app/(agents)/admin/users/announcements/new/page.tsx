'use client';
// Admin → Users → Announcements → New announcement.
import { useRouter } from 'next/navigation';
import { useT } from '@/components/providers/LocaleProvider';
import { BackLink } from '@/components/ui/BackLink';
import { PageHeader } from '@/components/ui/PageHeader';
import { AdminPage } from '../../../AdminPage';
import { AnnouncementForm } from '../AnnouncementForm';

export default function NewAnnouncementPage() {
  const t = useT();
  const router = useRouter();
  return (
    <AdminPage section="users" page={t('adminAccounts.mail.new')} translated>
      <PageHeader
        back={
          <BackLink href="/admin/users/announcements">{t('adminAccounts.mail.title')}</BackLink>
        }
        title={t('adminAccounts.mail.new')}
      />
      <AnnouncementForm
        onSent={(earlier) =>
          router.push(
            `/admin/users/announcements${earlier ? `/${encodeURIComponent(earlier)}` : ''}`,
          )
        }
      />
    </AdminPage>
  );
}
