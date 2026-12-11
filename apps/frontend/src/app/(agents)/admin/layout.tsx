'use client';

import { useAuth } from '@/components/providers';
import { hasAgentPermission } from '@/components/providers/AuthProvider';
import { useLocale } from '@/components/providers/LocaleProvider';
import { LOCALE_HTML_LANG } from '@/lib/i18n/locales';
import { AdminRequired } from './runs/shared';

export default function AdminLayout({ children }: { children: React.ReactNode }) {
  const { state } = useAuth();
  // The console is in the administrator's language. Its English-only pages
  // and parts mark themselves `lang="en"`, so every text says what it is in.
  const lang = LOCALE_HTML_LANG[useLocale().locale];
  // Withhold admin pages while access is checked, including during a refresh
  // that still holds the previous account's permissions. The parent layout
  // handles sign-in and session errors; this gate handles admin permission.
  if (state.loading) return null;
  if (!hasAgentPermission(state.user?.agent_access, 'agent.admin')) {
    return (
      <div lang={lang}>
        <AdminRequired />
      </div>
    );
  }
  return (
    <div lang={lang} className="admin-canvas flex min-h-full min-w-0 flex-col">
      {children}
    </div>
  );
}
