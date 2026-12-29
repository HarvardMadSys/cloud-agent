'use client';

import { useT } from '@/components/providers';
import { MemorySettings } from './MemorySettings';
import { SettingsPage } from '@/components/ui/SettingsPage';
import '@/lib/i18n/dictionaries/settings';

export function MemorySettingsView() {
  const t = useT();
  return (
    <SettingsPage title={t('settings.memory.title')}>
      <MemorySettings />
    </SettingsPage>
  );
}
