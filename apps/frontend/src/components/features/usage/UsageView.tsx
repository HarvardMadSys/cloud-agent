'use client';

import { useT } from '@/components/providers';
import { SettingsPage } from '@/components/features/settings/SettingsPage';
import { UsageSections } from './UsageSections';

export function UsageView() {
  const t = useT();
  return (
    <SettingsPage title={t('usage.title')}>
      <UsageSections />
    </SettingsPage>
  );
}
