'use client';

import { usePathname, useRouter } from 'next/navigation';
import { useEffect } from 'react';
import toast from 'react-hot-toast';
import { useAuth, useT } from '@/components/providers';

/**
 * Send this tab back to the start when another tab switched the account: the page it was on
 * belonged to the previous one, and is not drawn meanwhile.
 * Wraps `ProtectedRoute` because the switch passes through the session's loading state, which
 * unmounts everything under it.
 */
export function SessionSwitchWatcher({ children }: { children: React.ReactNode }) {
  const { sessionSwitched, acknowledgeSessionSwitch } = useAuth();
  const router = useRouter();
  const pathname = usePathname();
  const t = useT();
  const atStart = pathname === '/';

  useEffect(() => {
    if (!sessionSwitched) return;
    if (!atStart) {
      router.replace('/');
      return;
    }
    toast(t('session.switchedElsewhere'));
    acknowledgeSessionSwitch();
  }, [sessionSwitched, atStart, router, t, acknowledgeSessionSwitch]);

  if (sessionSwitched && !atStart) {
    return (
      <div className="flex items-center justify-center min-h-screen">
        <div className="h-12 w-12 animate-spin rounded-full border-4 border-gray-300 dark:border-white/15 border-t-blue-600"></div>
      </div>
    );
  }

  return <>{children}</>;
}
