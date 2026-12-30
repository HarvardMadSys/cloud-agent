'use client';
import Link from 'next/link';
import { useAuth } from '@/components/providers/AuthProvider';
import { useT } from '@/components/providers/LocaleProvider';
import { useSiteConfig } from '@/components/providers/SiteConfigProvider';
import { ProtectedRoute } from '@/components/features/auth/ProtectedRoute';
import { WaitlistPanel } from '@/components/features/auth/WaitlistPanel';
import { DeploymentFooter } from '@/components/DeploymentFooter';
import { buttonClass } from '@/components/ui/Button';
function Content() {
  const { state } = useAuth();
  const t = useT();
  const { branding } = useSiteConfig();
  if (!state.user)
    return (
      <div className="m-auto p-6">
        <Link className={buttonClass('secondary')} href="/">
          {t('waitlist.openAgent', { app_name: branding.appName })}
        </Link>
      </div>
    );
  return <WaitlistPanel key={state.user.id} />;
}
export default function WaitingListPage() {
  return (
    <ProtectedRoute>
      <main className="flex flex-1 items-center">
        <Content />
      </main>
      <DeploymentFooter />
    </ProtectedRoute>
  );
}
