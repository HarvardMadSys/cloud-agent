'use client';

import { useAuth, useLocale } from '@/components/providers';
import { MemoryScopePanel } from './MemoryScopePanel';
import { SettingsGroup, SettingsRow, SettingsSection } from '@/components/ui/SettingsRows';

export function UserMemorySettings() {
  const { state } = useAuth();
  const { t } = useLocale();
  const userId = state.user?.id;

  return userId ? (
    // A new account gets a fresh panel immediately, including before effects run.
    <MemoryScopePanel
      key={`user:${userId}`}
      account={userId}
      repo={null}
      title={t('settings.memory.hint')}
    />
  ) : (
    <SettingsSection title={t('settings.memory.hint')}>
      <SettingsGroup>
        <SettingsRow description={t('settings.memory.signIn')} />
      </SettingsGroup>
    </SettingsSection>
  );
}
